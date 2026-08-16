# P314A-D 監査レポート — Scoring Stabilization

対象リポジトリ: `split-probe-designer_public_release_v1.2`(P313実装後の状態)
方針: P314A/B/C/Dの監査部分はコード変更を一切行っていない。読み取り専用の実データ監査(`~/.split-probe-designer/run_history_store/`)+ コード監査のみ。実装は監査結果への承認後にP314D節以降で実施。

---

## P314A: Primer3 normalizationの実データ監査

### 方法
`~/.split-probe-designer/run_history_store/runs/*/run_db.sqlite3` を読み取り専用URI(`mode=ro`)で開き、132件の実運用run(`candidate_primer3_eval.eval_status='completed'`のrowが存在するもの)を対象に集計した。

### 重大な発見: sentinelバグ
132runのうち17run(13%)で`base_right_self_end_th`等が`-1.7976931348623157e+308`(`-sys.float_info.max`)という異常値を取っていることを発見した。1runあたり最大0.66%の候補に影響。これはPrimer3出力パース側の既存バグであり、P313/P314のスコアリング契約以前から存在する。

### クリーンな分布(outlier除外後、上位20run)

| 指標 | run間の範囲 | 平均 | 標準偏差 |
|---|---|---|---|
| median | 58.14–82.81 | 68.81 | 8.55 |
| **p95** | **127.32–157.31** | **147.92** | 8.28 |
| max | 191.46–248.78 | 217.44 | 17.76(不安定) |

target別分布(6ターゲット複合run): median 50.06–90.11、p95 131.64–162.87。arm長依存性は緩やか(38–54ntでmedian概ね68–78の範囲)。

### 正規化方式の比較

| 方式 | outlier耐性 | 結論 |
|---|---|---|
| A: 固定reference | 高い(clampで吸収) | **採用**(150.0固定) |
| B: run内min-max | **壊滅的**(sentinelバグ1件で他候補が1.0付近に圧縮される実例を確認) | 不採用 |
| C: robust run-relative(p05-p95) | 高い | 不採用(Aで十分、run間比較可能性を優先) |

### 決定(ユーザー承認済み)
`primer3_quality = clamp(1 - primer3_penalty / 150.0, 0, 1)`。150.0は132run監査のclean per-run p95平均(147.92、run間範囲127.32–157.31)を根拠とする、multi-run empirical p95 referenceとして固定。Provenance: `primer3_normalization_method=fixed_reference`, `primer3_reference_basis=empirical_multi_run_p95_v1`。

### P314A0: sentinelバグ修正(決定・実装済み)
`_is_valid_primer3_metric()`により、8つのmandatory primer3構造メトリクスのいずれかが非有限または`abs(value) > 1e6`の場合、`eval_status="invalid_primer3_metric"`、`primer3_metrics_valid=False`とし、`eligible_for_ranking`から除外する。0への置換は行わない。過去runのDBは書き換えない(新規runから適用)。

---

## P314B: selection_score / Structure QC契約整理

### 実測コスト(RNAfold実測)
`RNAfold --noPS`単体呼び出しの実測latency: **15.01ms/call**(30回試行平均)。

実運用最大run(`RUN_20260605T011628613907Z`)の実測値: `candidate_eval_count=6,274,190`、`screen_pass_count=1,549,214`(Primer3評価対象)。

**Option 3(全eligible候補にStructure QCを実行)の推定コスト**: 1,549,214候補 × 2鎖 × 15.01ms ≈ **12.9時間**。このrunの他フェーズ合計(blast_screen 1801s + primer3_eval 294s + candidate_eval 47s ≈ 2142秒 ≈ 36分)と比較して、Option 3は非現実的と判断(推測ではなく実測ベース)。

### 決定(ユーザー承認済み): Option 1採用
- `selection_score`: Tm + Primer3 + Repeat/complexityのみ。subset selection、Rank、Results defaultソートのsource of truth。
- `structure_adjusted_score`: 選抜後の候補のみに対し、selection_score用3成分 + Structureで別途計算。selection_scoreやRankを変更しない、補助評価。

---

## P314C: Legacy run compatibility監査

### 確認された重大バグ
`results_tab.py`の`_prepare_unified_rows`が、`candidate_score`テーブルの存在有無を区別せず「空dict」として扱っていたため、P313以前の全run(`candidate_score`テーブル自体が存在しない)をResultsで開くと**候補0件と表示される**バグを確認した。132件の実運用runは全てP313実装前に生成されたため、このバグの影響を受ける。

### 決定・修正(実装済み)
`_read_candidate_scores()`が`(rows_by_candidate_id, table_exists: bool)`を返すよう変更し、`table_exists=False`の場合は`_prepare_unified_rows`が旧来の`primer3_penalty`昇順ランキング経路にフォールバックする。Score列は"Legacy"と明示。過去runへの新スコア契約の遡及計算は行わない(当時のパラメータsnapshotが現在の契約に必要な値を含んでいるとは限らないため)。

---

## P314D: Structure engine failure契約監査

### コード追跡結果
1. `engine=='none'`: 正しく除外される(問題なし、`structure_status="not_requested"`)
2. 成功時: 正しく計算される(`structure_status="completed"`)
3. **修正前は実行失敗時にサイレントフォールバックが発生**: 両鎖の評価が失敗すると`strand_score_raws`が空のまま何も更新されず、"未リクエスト"と"失敗"が区別不能だった
4. reject_threshold超過時: hard rejectではなく連続ペナルティのみ(is_rejected_by_self_structureはwrite-only)

### 決定・修正(実装済み)
`structure_status`を`not_requested`/`completed`/`engine_failed`の3値で明示的に管理。片方の鎖でも失敗した場合は`engine_failed`とし、`structure_adjusted_score`はNULLのまま(Tm+Primer3+Repeatのみのフォールバック値を"structure_adjusted"と称して計算することを禁止)。`emit()`ログで明示的に失敗を記録。reject_threshold(→`structure_score_reference`に改名)はpost-selectionの品質正規化上限としての役割のみとし、hard rejectには使用しない(選抜後にのみ実行されるため、選抜の整合性上hard reject化は不可能という2段階アーキテクチャとの整合性を優先)。

---

*本レポートは2026-08-15時点のコードスナップショットと実データに基づく。P314D以降の実装はユーザー承認を受けて実施した。*
