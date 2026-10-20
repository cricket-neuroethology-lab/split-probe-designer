# Probe Plate Layout Designer v0.4.0 — 利用者マニュアル

本候補は入力順修正の検証用です。独立受入・統合リリースの承認ではありません。

## 入力と自動配置

1件以上のUTF-8 FASTAをImport FASTAで読み込み、入力ファイル一覧の順序を確認します。
同一の物理ファイルの二重読込は拒否します。同じgeneラベルでも、異なるFASTAは別の
sourceとして扱います。入力は明示target、candidate=識別子、末尾P1/P2を持ち、各ペアの
両側が1件ずつ必要です。P2が先でも正常です。配列はA/C/G/Tの大小文字を保持します。

新規配置の一覧・export行はFASTAのレコード順です。P1/P2やrankで並べ直しません。
wellは従来の役割別座標を保持するため、HorizontalのP2先行はB1→A1となり得ます。
これはレコード順の変更ではありません。配列の相補化やadaptor／initiatorの追加はしません。

Continuousはgeneブロックを順番に処理し、次の未使用pair slotへ進みます。別geneも同じ
プレートを使えますが、過去のgene／plateへ戻って空き埋めをしません。Target-separatedは
従来どおり行／列ブロック境界へ揃えます。Spanning Allow/Disallow、96-well・48pair容量を
確認してください。複数plateに対応します。手動well移動・編集はありません。

同一gene内の腕interleaveは入力順を保持します。geneを跨ぐ腕のinterleaveは
新規配置で明示的に拒否します。同じgeneが後の完全な別ブロックとして再登場するA,B,Aは
受理します。旧履歴は過去の割当を維持し、この新規入力制約で無効にしません。

## 命名とPlate Export

元名保持が既定です。必要ならGlobal namingまたはSelected FASTA namingでprefix／
normalized target等を明示します。命名変更はwellを移動しません。Unicodeは保持し、
重複名・空名・制御文字は拒否します。入力識別子が欠けた場合は推測で補いません。

Exportから新しい出力先を選びます。CSV／TSVはplateごと、XLSXにはデータ、layout、
Name Mapping、Metadataを含みます。データ列はPlate／Well／Name／Sequenceです。
新規export行は各plateに属する入力順で、well順の再ソートはしません。全体の順序と
source／ordinal対応はExport Manifestにも保持します。既存出力の上書きは拒否します。
XLSXの32767文字制限は切り詰めず拒否します。manifestのhashは完全性証拠で、
データを同時に書き換えられる相手に対する署名ではありません。

## Save Layoutとexport履歴

**Save Layoutは承認済み機能**です。exportを作らず、現在の配置を不変のsnapshotとして
保存します。LayoutsとExportsは別です。Save Layout成功をPlate Export完了と読まないで
ください。成功exportは出力内容の読戻し検証とDB完了の後に、別のverified eventとして
記録します。失敗したexportは成功履歴になりません。

Open read-onlyは保存済み割当を再配置せず表示します。Re-exportは新しい出力eventを
作り、旧receiptを上書きしません。旧順序の履歴は旧座標・旧export順序のまま維持します。
新しい入力順配置が必要ならEdit as Newを選びます。元snapshotは変更しません。

通常のDeleteはsoft deleteです。Storage ManagementでRestoreできます。
Permanently Deleteは既にsoft delete済みで依存関係がない対象のみ、確認の後に実行する
操作です。子layout／export／re-exportが残る場合は拒否します。外部exportやbackupを
自動削除しません。原本DBやWAL/SHMを直接削除してエラーを回避しないでください。

履歴先は既存のPPLD_HISTORY_DB指定、未指定なら従来の既定先です。実利用の履歴を
試験に使わず、新しい絶対パスを指定して画面のDatabase欄を確認してください。
GUI startupのoffscreen試験はnative desktop受入ではありません。統合installerや
Ubuntu実機の資格確認は、この候補の修正試験とは別です。

## 旧履歴を再出力するときの注意

V1履歴のExport／Re-exportは、元のP1/P2順・well順を保つ新しい出力を作ります。
新しいFASTA入力順へ自動変換はしません。GUIにはV1専用の警告はありません。
入力順の配置が必要な場合は、先にEdit as Newを選び、Working Layoutを確認して
新規出力してください。geneを跨いで腕がinterleaveした旧履歴は読出し・再出力できますが、
Edit as Newではgeneブロックエラーとなります。元の履歴は変わりません。
