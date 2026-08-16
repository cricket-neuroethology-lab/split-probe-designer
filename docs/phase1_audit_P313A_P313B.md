# P313A/B 監査レポート — Weighted Candidate Scoring Contract

対象リポジトリ: `split-probe-designer_public_release_v1.2`（P310/P311/P312実装後の状態）
方針: **コード変更は一切行っていない。** 読み取り専用のコード監査 + 実運用データ(`~/.split-probe-designer/run_history_store/`)への読み取り専用SQLクエリのみ実施。

**重要な前提修正**: 本監査の過程で、P310最終報告での分類の一部に誤りが判明した(詳細は§0)。訂正した上で以降を記述する。

---

## 0. 前提の訂正：現在すでに4系統の並行スコアリング機構が存在する

P310監査時点で「実効ランキング指標はprimer3_penaltyのみ、Scoringグループの重みは全て未接続」と報告したが、**これは`design_run_stub.py`(バックエンドパイプライン)に限った話としては正しいが、`results_tab.py`(Results画面)側には独立した重み付き合成スコア機構がすでに存在し、これが実際の表示順序を決定していることを見落としていた。** 訂正のうえ、現状を以下の4系統として整理する。

| # | 系統 | 計算場所 | 実際に使われる場面 | 状態 |
|---|---|---|---|---|
| 1 | `candidate_eval.rank_score`/`rank_order` | `design_run_stub.py:_build_candidate_eval_rows`(1000点から固定ペナルティ減算) | どこからも読まれない | **完全に死んでいる**(実データ照合: primer3_penalty順位との重複0/16) |
| 2 | `display_candidate_subset.subset_penalty`/`subset_weight` | `design_run_stub.py:_select_qc_candidate_subset`(`primer3_penalty + tm_pref_rank(順位!) + 常に0のoff-target/gc/repeatペナルティ`) | バックエンドの非重複選抜(`_weighted_interval_schedule_rows`)の並び替えキーとして実際に使用。結果の`rank_index`は§3で述べる通りResults側でも読まれる | **稼働しているが単位不整合**(生のΔG様値+**順位(整数)**を無次元加算) |
| 3 | `candidate_primer3_eval.primer3_penalty`単体 | `design_run_stub.py:_build_candidate_primer3_rows` | Results画面のSQL初期フェッチの`ORDER BY`(`_read_run_primer3_rows`相当, results_tab.py:814-816) | 初期取得順のみ。**最終表示順ではない**(§3参照) |
| 4 | `results_tab.py`の`_compute_final_penalty`/`_compute_penalty_breakdown` | Results画面内でオンザフライ計算(`results_tab.py:951-1028`) | **実際に画面へ表示される`final_rank`/行順を決定する**(`_prepare_unified_rows`, :1375-1382) | **これが事実上の"本番"スコアリング**。ただし後述の欠陥あり(§1.6, §1.3) |

系統4の内訳(`_compute_final_penalty`, results_tab.py:951-985):
```python
penalty = (
    weights["primer3_penalty_weight"]        * primer3_penalty            # 生の°C系合計値, 0-209.5
  + weights["tm_balance_penalty_weight"]      * abs(left_tm - right_tm)    # °C, 0-5.85
  + weights["gc_balance_penalty_weight"]      * gc_balance_penalty         # 独自定義(§1.2)
  + weights["structure_qc_penalty_weight"]    * structure_qc_penalty       # 常に0(§1.6)
)
```
`weights`は`run_context.json`の`design_defaults_snapshot.scoring`から`_read_scoring_weights()`(results_tab.py:849-878)で読まれ、これは`DesignParametersDialog`の Scoring グループの`primer3_penalty_weight`/`tm_balance_penalty_weight`/`gc_balance_penalty_weight`/`structure_qc_penalty_weight`の値と**同じキー名で直接一致しており、実際に読み書きの経路が繋がっている**(P310で私が追加した`sweep`/`search`セクションのマージとは独立に、`scoring`セクションは元から無条件で`run_context.json`へパススルーされていた)。つまりP310報告の「Scoringグループは全滅」は誤りで、**この4系統のみ生き残っている**。

**このこと自体が本チケットの前提(「primer3_penaltyのみに依存、rank_score等は使われない」)を裏付けると同時に、より深刻な問題を示している**: 系統4は単位の異なる値(°C合計値・°C差分・独自GC乖離指標・常に0の構造ペナルティ)を無次元のまま加重加算しており、**まさに本チケットが「やってはいけない」と明記しているアンチパターンが、Results画面の実際の表示順序を左右する形で既に本番稼働している。**

---

## 1. 各コンポーネントの監査結果

### 1.1 Tm

| 項目 | 内容 |
|---|---|
| 生値 | `base_left_tm`/`base_right_tm`(DB列名。Primer3の`PRIMER_LEFT/RIGHT_0_TM`) |
| 単位/範囲 | °C。実データ(1run, n=4328 completed候補): min 57 / median 60.2-60.5 / max 63 |
| 欠損条件 | `eval_status != 'completed'`のとき`NULL`(内訳は§1.3参照) |
| preferred Tm | `tm_pref`パラメータとして**存在する**(DesignParametersDialog、`design_defaults_snapshot.primer3.tm_pref`)。ただし用途は「グループ内の順位付け」(`_rank_tm_candidates`, design_run_stub.py:1546-1566)のみで、0-1スケールの品質値ではなく**単なる整数順位**(`tm_pref_rank`)を生成する。この順位が系統2(`subset_penalty`)に生の整数のまま加算されている |
| min/max Tm | `tm_min`/`tm_max`として**存在し、実際にhard filterとして機能している**(`_apply_tm_filters_and_preference`, design_run_stub.py:1569-1687)。target×anchor×gap単位でグループ化し、範囲外候補を除外。**グループ内の左右候補が全滅した場合はanchor全体を`left_empty`/`right_empty`として棄却**する — 個々の候補ではなくグループ単位の棄却である点に注意 |
| ΔTm | `abs(left_tm - right_tm)`。実データ: min 0 / median 1.47 / max 5.85。系統4で`tm_balance_penalty`として使用(重み0.8) |
| Hard filter? | **YES**(tm_min/tm_max範囲外 + Primer3自体がTm計算不能な場合の両方) |
| Ranking candidate? | YES(ただし現状は`tm_pref_rank`という順位、または`tm_balance_penalty`という別軸のいずれかが場当たり的に使われており、両者は統合されていない) |
| Source | `design_defaults_snapshot.primer3.{tm_min,tm_pref,tm_max}` — DesignParametersDialogのPrimer3グループから到達(既存、P310以前から生きていたA分類) |

### 1.2 GC

| 項目 | 内容 |
|---|---|
| 生値 | `left_gc_fraction`/`right_gc_fraction`(0-1の割合、child_candidateテーブル、生成時に全候補について計算) |
| 単位/範囲 | fraction。実データ(全candidate、フィルタ前): min 0.185 / median 0.43-0.45 / max 0.833 |
| 欠損条件 | 欠損しない(候補生成時に必ず計算される) |
| preferred GC | **コードベース全体を検索して1件もヒットしない(`gc_pref`は存在しない)**。GC側にはmin/maxのみが公式パラメータとして存在する |
| min/max GC | `gc_min_fraction`/`gc_max_fraction`として存在、hard filterとして機能(候補生成時点、`_generate_split_probe_candidates`内) |
| 系統4の`gc_balance_penalty` | `abs(left_gc% - 50) / 10 + abs(right_gc% - 50) / 10` — **「50%が理想」という、どのパラメータにも紐付かない決め打ちの前提**をコードが独自に持っている(results_tab.py:971-975)。gc_min/gc_maxの中点(例えばmin=40%,max=65%なら52.5%)とも一致しない、根拠不明の定数 |
| Hard filter? | YES(gc_min/gc_max) |
| Ranking candidate? | 現状`gc_balance_penalty`として系統4にのみ使用。**科学的根拠のある「preferred GC」が存在しないため、正規化式を確定できない — STOP条件に該当(後述§3-2)** |

### 1.3 Primer3 structure(8成分)

| 項目 | 内容 |
|---|---|
| 生値 | `base_left_self_any_th`, `base_left_self_end_th`, `base_left_hairpin_th`, `base_right_self_any_th`, `base_right_self_end_th`, `base_right_hairpin_th`, `base_pair_compl_any_th`, `base_pair_compl_end_th` |
| 単位 | **全て°C**(Primer3の`*_TH`値は二次構造の融解温度。他のTm値と物理単位は同じ) — 8成分間では単位混在ではない点は明記しておく |
| 範囲(実データ, completed n=4328) | self_any/self_end/compl_any/compl_end: median 0(多くが0)、max 24-35。hairpin_th: median 33.6-35.3、max 70.8-71.5(**支配的な寄与項**) |
| `primer3_penalty`(8成分単純合計) | min 0 / median 60.66 / max 209.5 |
| 欠損条件 | `eval_status != 'completed'`で全てNULL |
| eval_status内訳(実データ, n=28200, 1run) | `constraint_failed` 12351(44%) / `completed` 4328(15%) / `skipped_screen_fail` 11521(41%)。**pass_pair=1(16679件)のうち74%がPrimer3自体のTm計算失敗で脱落している** — 非常に大きい脱落率 |
| Hard filter? | 直接の閾値なし(`PRIMER_MAX_HAIRPIN_TH`等は未設定、既存監査で確認済み)。ただし`eval_status=='completed'`という間接的hard filterは既に存在する(Primer3がTmを計算できないと丸ごと除外) |
| Ranking candidate? | YES。現状唯一「単位が一貫した」合成値だが、**上限のない生のΔG系合計値**であり0-1化のreference rangeが未定義 |

### 1.4 Off-target

| 項目 | 内容 |
|---|---|
| 生値 | `bowtie_hit_count`, `tile_hit_count`, `left/right_shortest_hit_count`, `left/right_longest_hit_count`, `left/right_safe_max_len_nt` |
| 実データ(1run, screening_complete=1, n=16679) | `bowtie_hit_count`/`tile_hit_count`: **min=median=max=0**(このrunでは全候補が完全にヒットなし)。`half_blast_screen`の`shortest_hit_count`/`longest_hit_count`: **値は0か1のみ**(median=1, mean≈0.84) — 2値しか取らない |
| `safe_max_len_nt` | 実データ範囲 24-28nt(median/max 28)。これは唯一、パス後候補間で実際に分散のある連続値だが、「安全マージン」という別の意味の量であり、hit_countそのものの連続化ではない |
| Hard filter? | YES(`hit_count <= 1`で pass、既存実装) |
| Ranking candidate? | **実データで確認した限り、pass後の候補間でhit_countは0/1の2値しか取らず、意味のある連続量として使えない**。ユーザーの想定通り「捏造しない」対象に該当する。`safe_max_len_nt`(アーム長に対する安全マージン)は候補として検討可能だが、これを品質軸として採用してよいかは科学的判断が必要(下記STOP候補) |
| Source | `candidate_eval`/`tile_bowtie_screen`/`half_blast_screen`テーブル。現在ranking系統には一切使われていない(系統1のみ、しかも死んでいる) |

### 1.5 Repeat / complexity

| 項目 | 内容 |
|---|---|
| 生値 | `left/right_max_homopolymer_nt`, `left/right_low_complexity_score`(dinucleotide entropy), `left/right_repeat_copy_count` |
| homopolymer 実データ(pass_pair=1, n=16679) | min 2 / median 3 / max 4 — **3値のみ**(2,3,4)。hard filter閾値(`max_homopolymer_nt`, default 4)ぎりぎりまで使われている |
| low_complexity_score(entropy) 実データ | min 2.14 / median 3.49-3.50 / max 3.87 — **連続的な分散があり**、hard filter閾値(`low_complexity_entropy_min`, default 1.50)から実際の分布最小値(2.14)まで余裕がある。continuous scoring componentとして使える可能性が高い |
| repeat_copy_count 実データ | **pass_pair=1の候補では常に0**(min=median=max=0)。これは`pass_repeat_motif = (repeat_copy_count == 0)`という定義上、hard filterを通過した時点で必然的に0になるため。**hard filter通過後は分散ゼロ — 単独では連続スコアに使えないことをデータで確認済み** |
| Hard filter? | 3指標とも既にhard filterとして機能(候補生成時) |
| Ranking candidate? | homopolymer(離散・3値)とentropy(連続)は候補になりうる。repeat_copy_countは実データにより**使用不可であることが確定**(推測ではなく確認済み) |

### 1.6 Full-probe Structure QC(P311後に保存)

| 項目 | 内容 |
|---|---|
| 生値 | `mfe_kcal_mol`, `paired_count`, `unpaired_count`, `paired_fraction`, `max_stem_bp`, `max_loop_nt`, `structure_dot_bracket`, `self_structure_score_raw`, `self_structure_penalty` |
| **方向性(科学的根拠込みで確定)** | `viennarna_adapter.py:237` および `rnastructure_adapter.py:285`: `score_raw = round(abs(min(0.0, energy_kcal_mol)), 4)`。すなわち**MFEが0以上なら score_raw=0、MFEが負に大きいほどscore_raw(=penalty)が大きくなる**。penaltyは`score_after = score_before + penalty`という「悪化させる」向きで使われている。**より安定な自己構造(MFEがより負)ほど悪い、というのはRNA二次構造の標準的解釈(自己折り畳みが強いほどターゲットとのハイブリダイゼーションを阻害する)と整合しており、コード上明確に確認できる** — これは推測ではない |
| alert_level閾値 | `single_warn_threshold=3.0`, `single_reject_threshold=8.0`(kcal/mol、score_raw基準)。**両エンジンとも完全に同一の値でハードコード**されている(viennarna_adapter.py:172-173, rnastructure_adapter.py:203-204) |
| **DesignParametersDialogとの接続** | `evaluate_full_probe_single_structure()`の呼び出し(design_run_stub.py)は`config={"asset_db_path": ...}`のみを渡しており、`single_warn_threshold`/`single_reject_threshold`のキーは一切渡されていない(既存監査で確認済み、再確認)。**つまりUIの「Alert threshold」「Reject threshold」フィールドは現在完全に無視され、常にハードコードされた3.0/8.0が使われている** |
| is_rejected_by_self_structure | `alert_level in {"fail","reject","error"}`で計算されるが、**design_run_stub.py内でこの値を読んで候補を除外する処理は存在しない**(書き込み専用、P311修正後も変更していない) |
| 実データ(history_db, 全run合算, n=12757) | `self_structure_score_raw`/`penalty`: min 0 / median 1.6 / max 10.1。alert_level内訳: info 9203 / none 778 / warn 2773 / **reject 3件のみ** |
| mfe_kcal_mol / paired_fraction 実データ | **全12757件でNULL**(P311修正前のバグの影響。今後の新規runからは正しく保存される) |
| 系統4の`structure_qc_penalty`(results_tab.py:925-949) | `detail_json.get("paired_percent")`, `detail_json.get("stem_count")`, `detail_json.get("has_alert")`を参照するが、**実際のdetail_jsonにはこれらのキーは存在しない**(実データで確認: 実際に入っているのは`energy_kcal_mol`, `engine`, `probe_id`, `rnafold_executable`, `status`, `stderr`, `stdout`, `temperature_c`, `work_dir`のみ)。`mfe`だけは`rec.get("mfe_kcal_mol")`(テーブル直列)を見ているが、これも歴史的に常にNULLだったため、**`_compute_structure_qc_penalty()`は事実上常に0.0を返す、死んだ計算である**ことが実データで確認できた |
| Hard filter? | **現在は掛かっていない**(is_rejected_by_self_structureはwrite-only)。P313Bで正式にhard rejectにするかは要判断 — 下記STOP候補 |
| Ranking candidate? | 理論上は`score_raw`(またはpenalty)がそのまま使えそうに見えるが、alert/reject閾値がUIと接続されていない現状では「良い/悪い」の絶対的な境界(0-1正規化のupper bound)をどこに置くかが未確定 |

### 1.7 Annotation exclusion

確認事項の通り**hard reject専用**。`reject_reason="excluded_annotation"`、`pass_pair`を強制的に0にし、Primer3/off-targetスクリーニングを含む一切の下流評価に入らない(P312実装、design_run_stub.py:2996-3020付近)。スコアコンポーネントではない。✓ 確認完了。

### 1.8 まとめ表

| Component | Raw metric | Range/units | Missing condition | Hard filter? | Ranking candidate? | Source |
|---|---|---|---|---|---|---|
| Tm(範囲) | base_left_tm/base_right_tm | °C, 実測57-63 | eval_status≠completed | **YES**(グループ単位) | 部分的(tm_pref_rank=順位のみ) | primer3.tm_min/tm_max |
| Tm(preferred距離) | |tm-tm_pref| | °C | 同上 | いいえ(順位のみ) | YES候補 | primer3.tm_pref |
| ΔTm | \|left_tm-right_tm\| | °C, 実測0-5.85 | 同上 | いいえ | YES(系統4のみ、未正規化) | 派生値 |
| GC(範囲) | left/right_gc_fraction | fraction, 0.185-0.833 | 欠損しない | **YES** | いいえ | candidate_generation.gc_min/max_fraction |
| GC(preferred) | — | — | **存在しない** | — | **STOP: gc_pref未定義** | — |
| Primer3構造(8成分) | base_*_th | °C, 各0-71 | eval_status≠completed | いいえ(間接的のみ) | YES(現行唯一の主力信号) | 派生(primer3出力) |
| primer3_penalty | Σ8成分 | °C合計, 実測0-209.5 | 同上 | いいえ | YES | 派生値 |
| Off-target hit count | bowtie/blast hit_count | 整数, 実測0-1のみ(pass後) | screening未実施でNULL相当 | **YES**(<=1) | **いいえ(実データで2値のみ確認)** | candidate_eval/tile_bowtie_screen/half_blast_screen |
| Off-targetマージン | safe_max_len_nt | nt, 実測24-28 | 同上 | いいえ(副産物) | 要判断(STOP候補) | half_blast_screen |
| Homopolymer | max_homopolymer_nt | nt, 実測2-4(pass後) | 欠損しない | **YES** | 要判断(離散3値) | candidate_generation.max_homopolymer_nt |
| Low-complexity | dinucleotide entropy | 実測2.14-3.87(pass後) | 欠損しない | **YES** | **YES(実データで連続性確認)** | candidate_generation.low_complexity_entropy_min |
| Repeat motif | repeat_copy_count | 整数 | 欠損しない | **YES** | **いいえ(実データでpass後は常に0と確認)** | candidate_generation.repeat_motif_min_repeats_* |
| Structure QC | self_structure_score_raw/penalty | kcal/mol由来, 実測0-10.1 | engine='none'またはP311修正前データ | いいえ(現状) | 方向性確定・閾値要判断(STOP候補) | full_probe_qc_engine + ハードコード閾値 |
| Annotation exclusion | — | — | — | **YES(専用)** | 対象外(確認済み) | target_annotations snapshot |

---

## 2. P313B — Hard filter / Continuous scoring 分類（提案）

### A. Hard rejection(確定できるもの)

1. invalid/noncanonical bases(`_is_canonical_dna`) — 既存
2. GC min/max外 — 既存
3. homopolymer閾値超過 — 既存
4. low-complexity(entropy)閾値未満 — 既存
5. repeat motif閾値超過(copy_count>0) — 既存
6. annotation exclusion overlap — 既存(P312)
7. off-target screening失敗(`blast_screen_pass`/`tile_screen_pass`) — 既存
8. Primer3評価失敗(`eval_status in {constraint_failed, error}`) — 既存
9. Tm min/max範囲外(グループ単位棄却) — 既存(`_apply_tm_filters_and_preference`)

これら9項目は**現在もすべて実装済みのhard filter**であり、新規実装は不要。P313Dでは「これらを通過したか」を`eligible_for_ranking`として一箇所に集約する作業のみ必要。

### B. 要判断(STOPに該当、下記§3参照)

10. Structure QC `alert_level == 'reject'`(またはscore_raw >= reject_threshold)をhard rejectにするか — **現状は何もしていない(write-onlyのis_rejected_by_self_structureのみ)**。ユーザー確認が必要
11. Structure QC engine自体が失敗(RNAfold実行エラー等)した場合の扱い — 現行コードの挙動を別途確認する必要あり(本監査では未確認)

### C. Continuous scoring(hard filter通過後、実データで連続性を確認できたもの)

- Tmのpreferredへの距離(範囲内候補間の連続量として使用可能。ただし閾値/preferredの意味は確定済み)
- Primer3 8成分(単位は揃っている°Cベース。ただし0-1化のreference rangeは未確定 → STOP)
- Low-complexity entropy(実データで連続性確認済み)
- (要判断)Off-target `safe_max_len_nt`マージン
- (要判断)Structure QC `score_raw`(方向性確定、閾値の扱いが要判断)

### D. Continuous scoringに使わないもの(実データで確定)

- Repeat motif copy_count(hard filter通過後は分散ゼロ)
- Off-target hit_count そのもの(hard filter通過後は0/1の2値のみ)
- Homopolymer(3値のみ、continuous扱いは可能だが実質「離散ペナルティ」に近い性質である点は明記が必要)

---

## 3. 実装停止条件(P313指示に基づき、推測せず報告)

以下は「良い/悪いの方向」「正規化range」「既存default値の科学的意味」のいずれかがコードから確定できない項目である。ユーザー判断を仰ぎたい。

### STOP-1: GC preferred値が存在しない

`gc_pref`はコードベースのどこにも存在しない。GCにはmin/maxのhard filterのみが定義されている。一方で`results_tab.py`の`gc_balance_penalty`は独自に「50%が理想」という根拠不明の前提を持っている。

**選択肢**:
- (a) GCはcontinuous scoringに含めず、hard filter(min/max)のみとする
- (b) `gc_pref_fraction`を正式パラメータとして新規追加する(ユーザー指定の通り、勝手に導入せず提案のみ)
- (c) `(gc_min+gc_max)/2`を暫定preferredとして採用する(これも一種の推測になるため、明示的な承認が必要)

### STOP-2: Off-target hit_countに連続量としての意味があるか

実データで、pass後の候補間でhit_countが0/1の2値しか取らないことを確認した。`safe_max_len_nt`(BLASTスクリーニングで安全と判定される最大アーム長)には連続的な分散があるが、これを「off-target品質」として使ってよいかは以下の理由で判断が必要:
- アーム長は既に`half_len_min/max_nt`というhard filterの範囲内で選ばれているため、safe_max_len_ntとの差分がどこまで「off-target安全性」を意味するかは設計判断が必要
- そもそも本チケットの原則(「意味のある連続量が無ければ捏造しない」)に照らすと、**off-targetはhard filterのみとし、weight UIからは除外(説明変更)するのが最も安全な選択**に見えるが、これはユーザー確認事項とする

### STOP-3: Structure QCの閾値・重みが現在ハードコードで、UIとの接続方針が未確定

- `single_warn_threshold=3.0`/`single_reject_threshold=8.0`はアダプタ内にハードコードされ、DesignParametersDialogの「Alert threshold」「Reject threshold」フィールドとは接続されていない
- score_rawの方向性(高いほど悪い)は確定できたが、**「reject_threshold=8.0を悪化の上限として0-1正規化してよいか」は科学的というよりエンジニアリング上の設計判断**であり、ユーザー確認を推奨する
- Structure QC engine自体の実行失敗(RNAfold等が起動できない場合)がある場合の扱いも未調査(本監査スコープ外、P313D着手前に別途確認が必要)

### STOP-4: 既存UIのdefault重み値に算術的根拠がない

`primer3_penalty_weight=1.0`, `tm_balance_penalty_weight=0.8`, `gc_balance_penalty_weight=0.4`, `structure_qc_penalty_weight=1.2`という現行デフォルト値は、コード中に根拠を示すコメント・文献参照が一切なく、かつ`structure_qc_penalty_weight`は常に0の値に掛かる(無意味)、`gc_balance_penalty_weight`は科学的根拠のない50%仮定に掛かる、という状態である。**これらの値をそのまま新スコア契約のdefaultとして引き継ぐことは適切ではないと考えられるが、新しいdefault値を勝手に決めることもチケットの指示に反する。** ユーザーの意向確認が必要。

### STOP-5(参考・軽微): `tm_penalty`/`gc_penalty`という、上記4つとは別にもう一組の「使われていない」Scoringウィジェットが存在する

P310でofftarget_penalty/repeat_penalty(非表示ウィジェット)は削除したが、**`tm_penalty`(default 10.0)と`gc_penalty`(default 10.0)という、現在も表示されているが`results_tab.py`のどの計算からも参照されないウィジェットが残っている**ことが今回判明した。P313Eで正式契約に統合するか削除するかの判断が必要。

---

## 4. P313H関連の未確定事項(実装前に要再確認)

`results_tab.py`の`_prepare_unified_rows`は、`display_candidate_subset`テーブルに存在する候補のみを表示対象とする(`subset_index`にないcandidate_idは`continue`でスキップ、results_tab.py:1359-1361)。つまり**バックエンドの`_select_qc_candidate_subset`(既定`subset_limit`)がResults表示の母集団を実質的に決めている**ことが判明した。P310時点の報告で述べた「バックエンド上限50 vs UI上限100」という乖離の正確な発生箇所(`_DEFAULT_PRIMER3_TOP_N=100`が具体的にどのコードパスで使われるか)は、本監査だけでは確定できなかった。P313H着手時に再確認する。

---

## 5. 実データ監査の方法(再現性のため記録)

- 対象: `~/.split-probe-designer/run_history_store/runs/RUN_20260713T133148696550Z/run_db.sqlite3`(1 run, 28200 child candidate)、および`~/.split-probe-designer/run_history_store/run_history.sqlite3`の`full_probe_single_structure_qc`テーブル(198 run分, 12757 probe評価)
- 全てPython `sqlite3`モジュールで`mode=ro`の読み取り専用URIで接続。書き込みは一切行っていない
- これはユーザー自身の実運用データであり、他のrunでも同じ傾向か(例えば別ゲノム・別ターゲットでもoff-target hit_countが2値のみか)は未検証。**本監査は1つの代表的なrunの分析であり、全run共通の普遍的傾向と断定はしない**

---

*本レポートは2026-08-15時点のコードスナップショットと実データに基づく。P313C以降の実装は、上記STOP-1〜5への回答を受けてから着手する。*
