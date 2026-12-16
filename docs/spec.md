# hatoq — ソフトウェア仕様書

- バージョン: 0.1.0
- プロジェクト名: `hatoq`
- 対象: Python CLI / Python API / Google Apps Script

## 1. 目的

Gmail の既存の下書きをプログラムから指定日時に送信予約する。予約登録後は PC の常時起動や独自の常設サーバーを必要としない。既存 Draft ID を用いて送信し、本文、添付ファイル、宛先、返信スレッドを再構築しない。Gmail 標準の「送信予定」への登録は対象外とする。

## 2. 要件

- 下書き一覧（予約状態付き）、Draft ID 単位の予約登録・日時変更・取消。
- Gmail 検索条件または全件指定による未予約の下書きの一括予約、送信待ち予約の一括取消。
- Gmail ラベルを予約情報の唯一の永続的な保存先とする。
- GAS の単一の時間トリガーで自動送信する。実行間隔は設定で変更できる。
- GAS と API の日時は UTC、CLI の日時入力・表示はローカル環境のタイムゾーンを既定とする。
- 送信時点の最新の下書きを送信する。予約後の編集検知、内容ハッシュの保存は行わない。
- 送信・取消履歴を保存しない。成功時は通知せず、送信失敗と予約の不整合のみ本人宛てにメール通知する。
- Python ライブラリ、CLI、JSON 出力、診断コマンド、初期設定ガイドを提供する。

将来拡張: 自然言語日時入力、対話的選択、複数アカウント、Web UI、MCP、自動デプロイ。

## 3. アーキテクチャ

```mermaid
flowchart TD
    A[Python CLI / API] -->|OAuth / scripts.run| B[GAS API]
    B --> C[Gmail labels and drafts]
    D[Time trigger: configurable interval] --> E[GAS worker]
    E --> C
    E -->|drafts.send| F[Gmail sent mail]
    E -->|failure only| G[Notification to account owner]
```

GAS Advanced Gmail Service を使用する。各ユーザーが自身の GAS プロジェクトをデプロイする。予約キュー用の PropertiesService、SQLite、外部データベースは使用しない。予約・送信履歴に該当しない情報（実行間隔、表示用タイムゾーンなどの設定、最終実行時刻・直近の実行時間などのトリガー健全性情報、不正ラベルの通知済み ID）は PropertiesService 等に保存できる。

## 4. Gmail ラベル仕様

予約ラベルの形式を以下とする（暫定）。

```text
hatoq/pending/20261214T0900+0900_r123456
hatoq/sending/20261214T0900+0900_r123456
hatoq/notify/20261214T0900+0900_r123456_draft-not-found
```

- `pending` / `sending` / `notify`: 状態。常に固定の位置に置く。
- `20261214T0900+0900`: 送信予定日時。分精度で、予約時の UTC オフセットを付けたローカル時刻とする。Gmail 上で読めるようにするための表記で、送信判定は UTC に正規化して行う。オフセットは `[+-]HHMM`、範囲は -1200〜+1400。
- `r123456`: Draft ID。`^[A-Za-z0-9-]{1,64}$` に一致するもののみ受け付ける。エンコードは行わず、一致しない下書きの予約は拒否する。
- `draft-not-found`: 通知理由（notify のみ）。§11 の固定の分類で、`[a-z-]+` とする。
- 区切り文字 `_` は Draft ID・日時・理由のいずれにも現れないため、解析は一意に定まる。

厳密な形式は以下の正規表現とする。

```text
^hatoq/(pending|sending)/(\d{8}T\d{4}[+-]\d{4})_([A-Za-z0-9-]{1,64})$
^hatoq/notify/(\d{8}T\d{4}[+-]\d{4})_([A-Za-z0-9-]{1,64})_([a-z-]+)$
```

setup は親ラベル `hatoq`、`hatoq/pending`、`hatoq/sending`、`hatoq/notify` を作成し、teardown 以外では削除しない。親ラベルは予約として扱わない。予約ラベルは状態ごとに色を付ける（pending: 青系、sending: 黄系、notify: 赤系。Gmail API が許可するパレットから選ぶ）。notify の赤色は、Gmail 上で失敗に気付く手がかりとする。

Gmail のラベルはメッセージ単位で付き、スレッドのラベルは各メッセージのラベルの和として表示される。下書きを編集すると下書きのメッセージ ID が置き換わるため、下書きメッセージに付けたラベルは編集で失われる可能性がある（要検証）。そのため、予約の正本は専用名前空間内のラベルリソースの存在と名前とし、スレッドへの付与は表示用の補助とする。付与できない場合や編集で外れた場合でも予約は有効である。この場合、Gmail のサイドバーにはラベルが存在するが、下書きに予約ラベルが表示されるとは限らない。

- 同一 Draft ID の予約ラベル（pending/sending/notify）は最大1個。
- 予約登録: pending ラベルを作成し、可能ならスレッドに付与する。
- 日時変更: pending ラベルをリネームする。
- 取消: pending ラベルリソースを削除する。下書きは削除しない。`--force` 指定時のみ sending/notify ラベルも削除できる。
- 送信成功: ラベルリソースを削除する。
- 送信失敗・結果不明: notify にリネームし、通知の送信に成功したら削除する。
- ラベル一覧を取得し、上記の形式に厳密に一致するラベルのみを予約として扱う。

不整合の扱い:

- 重複: 同一 Draft ID に複数の予約ラベルがある場合、いずれも自動送信しない。最も早い予定時刻に達した時点で、pending のものをすべて notify（理由 `duplicate`）に変更して通知する。
- 不正: `hatoq/` 配下にあり、親ラベルでも形式一致でもないラベル。予約として扱わず送信しない。ワーカーは新たに見つけた不正ラベルについて1回だけ通知する。CLI はすべてのコマンドで警告し、`drafts --scheduled`・`status`・`doctor` に表示する。`doctor --fix` で削除できる。
- 孤立: pending ラベルに対応する下書きが存在しない。一覧では `orphaned` と表示し、期限到達時に notify（理由 `draft-not-found`）とする。

ユーザーによるラベルの直接作成・削除・リネームも予約に影響する。単にスレッドからラベルを外すだけでは取消にならない。MVP では CLI による操作を推奨する。専用名前空間を通常のメール分類に使用しない。

ラベル数上限、ラベル名に使う文字（`+`、`_`、`-`）と長さの制約、親ラベルによるネスト表示、ラベル色、下書きのみのスレッドへの付与可否、編集後の表示維持は PoC で検証する。

## 5. CLI 仕様

| コマンド | 動作 |
|---|---|
| `hatoq setup` | 認証、接続・デプロイ確認、親ラベル作成、トリガー登録、表示用タイムゾーンの保存 |
| `hatoq doctor [--fix]` | セットアップ各段階と予約ラベルの診断。`--fix` で不正ラベルを削除 |
| `hatoq drafts [--query Q] [--scheduled]` | 下書き一覧（予約状態付き）。`--scheduled` は予約のみ（孤立・重複を含む） |
| `hatoq schedule DRAFT --at DATETIME` | 送信予約 |
| `hatoq schedule --query Q --at DATETIME` | 検索条件に一致する未予約の下書きを一括予約 |
| `hatoq schedule --all --at DATETIME` | 未予約の全下書きを一括予約 |
| `hatoq reschedule DRAFT --at DATETIME` | 日時変更 |
| `hatoq cancel DRAFT [--force]` | 予約取消。`--force` は sending/notify も削除 |
| `hatoq cancel --query Q` / `hatoq cancel --all` | 送信待ち予約の一括取消 |
| `hatoq status` | トリガー、実行間隔、最終実行時刻、直近の実行時間と1日あたりの推定合計、予約件数、通知待ち・不整合件数 |
| `hatoq teardown [--purge]` | トリガーと hatoq ラベルをすべて削除（下書きは保持）。`--purge` でローカルの設定・トークンも削除 |

`--at` は必須とする。即時送信のコマンドは設けない。

```bash
uv tool install hatoq  # 公開後
hatoq setup
hatoq drafts
hatoq drafts --query 'to:alice@example.com' --json
hatoq schedule r123456 --at '2026-12-14 09:00'
hatoq schedule r1234 --at +2h        # 一意な前方一致、相対指定
hatoq drafts --scheduled
hatoq reschedule r123456 --at '2026-12-15 10:00'
hatoq cancel r123456
hatoq schedule --query 'label:outbox' --at '2026-12-14 09:00'
hatoq cancel --all
hatoq status
```

### 5.1 下書きの指定

- DRAFT は Draft ID、または一意に定まる Draft ID の前方一致とする。複数一致は候補を表示して終了コード2、該当なしは終了コード4。
- `--query` は Gmail 検索構文とし、`drafts.list` の `q` パラメータに渡す。
- DRAFT、`--query`、`--all` は排他的。
- `drafts` は ID、予約状態（予定日時または通知理由）、宛先、件名、更新日時を表示する。更新日時の新しい順に並べる。

### 5.2 確認と出力

予約時の確認表示の例:

```text
To:      alice@example.com 他2名（Bcc 1名）
Subject: Meeting on Monday
Send at: 2026-12-14 (月) 09:00 +09:00 — 2日3時間後 (2026-12-14T00:00:00Z)
予約しますか? [y/N]
```

- schedule は宛先、件名、送信予定（ローカル時刻、曜日、UTC オフセット、相対時間、UTC）を表示し確認を求める。
- 宛先（To/Cc/Bcc）が空の下書きは、単一予約では警告して確認を求め、一括予約では対象外とする。送信時点で宛先が空なら送信失敗として通知する。
- reschedule は変更前後の日時を表示し確認を求める。
- 単一の cancel は確認しない（下書きは残り、再予約できるため）。`--force` 時は「送信済みの可能性がある」旨を表示し確認を求める。
- `--yes` は確認の省略、`--dry-run` は検証のみで、すべての変更系コマンドで使える。
- 標準入力が TTY でなく `--yes` もない場合は確認を待たず、終了コード2で終了する。
- `--json` はすべてのコマンドで使える。変更系コマンドで `--json` を使う場合は `--yes` または `--dry-run` を必須とする。
- GAS の応答に含まれる最終実行時刻が実行間隔の3倍より古い場合、または不正ラベル・通知待ちがある場合、すべてのコマンドで標準エラーに警告する。
- 終了コード: 0 成功、1 実行エラー、2 入力不正、3 認証エラー、4 状態競合・対象なし、5 一時的エラー（ロック取得待ちのタイムアウトなど、再試行可能）。
- 標準出力は結果、標準エラーは診断。

### 5.3 一括操作

- `schedule --query Q` / `schedule --all`: 全ページの下書き一覧から、予約ラベル（pending/sending/notify）がなく、宛先が1件以上ある Draft ID を抽出し、同一時刻で予約する。不正・重複ラベルに関連する Draft ID は安全のため除外する。既存予約は変更しない。除外した件数と理由を表示する。
- `--all` の対話確認では、`y` ではなく対象件数の入力を求める。
- `cancel --query Q` / `cancel --all`: 対象の下書きの pending 予約のみを削除する。sending/notify は対象外。下書きは保持する。
- 対象の件名・宛先・件数を表示して一度だけ確認する。`--yes` と `--dry-run` をサポートする。
- 確認時の対象 ID と予約ラベルのスナップショットを API に渡し、ロック取得後に再検証する。確認後に追加された下書き・予約は対象に含めない。競合した項目はスキップする。
- CLI は確認済み対象を一定件数（暫定50件）ごとに分割して API を呼ぶ。API は呼び出しごとにロックを取得・解放する。分割しても確認済み対象を超えない。
- 一括処理は非トランザクション型とし、項目単位で成功・スキップ・失敗を返す。成功分はロールバックしない。部分失敗は終了コード1、競合のみは4、対象0件は正常終了とする。ロック取得待ちで中断した場合は、処理済みの結果を出力して終了コード5とする。再実行時は現在の状態から対象を再抽出する。
- 一括予約で同時刻に達したメールはワーカーが順次送信する。厳密な同時送信は保証しない。予約時に、同一時刻の予約数が許容遅延内の処理能力（1回あたりの送信上限 × 許容遅延内の実行回数）を超える場合と、1日の送信上限の目安（一般アカウントで約500通）を超える場合は警告する。
- 一括操作の結果は CLI に返すのみで、履歴として保存しない。予約登録・取消の操作エラーは CLI に表示し、予定時刻の送信失敗のみメール通知する。

## 6. Python API

```python
from datetime import datetime
from zoneinfo import ZoneInfo

from hatoq import Scheduler

tz = ZoneInfo("Asia/Tokyo")
scheduler = Scheduler(profile="default")
drafts = scheduler.list_drafts(query="to:alice@example.com")
scheduler.schedule("r123456", datetime(2026, 12, 14, 9, 0, tzinfo=tz))
jobs = scheduler.list_jobs()
scheduler.reschedule("r123456", datetime(2026, 12, 15, 10, 0, tzinfo=tz))
scheduler.cancel("r123456")
result = scheduler.schedule_all(datetime(2026, 12, 14, 9, 0, tzinfo=tz), query="label:outbox")
result = scheduler.cancel_all()
```

- 日時はタイムゾーン付きの `datetime` のみを受け付ける。naive な `datetime` と文字列は ValidationError とする。文字列の解釈は CLI 層で行う。ラベルの表示用オフセットには、指定された `datetime` のその時点の UTC オフセットを使う。
- `schedule_all(send_at, *, query=None, draft_ids=None)`、`cancel_all(*, query=None, expected_labels=None)`。`query` 省略時は全件を対象とする。確認用スナップショット（`draft_ids`、`expected_labels`）を任意に指定でき、省略時は呼び出し時に取得する。
- 一括操作は BatchResult（成功・スキップ・失敗の項目別結果）を返す。型付きデータモデルを返す。ライブラリ内で対話入力しない。

例外と CLI の終了コードの対応:

| 例外 | 内容 | 終了コード |
|---|---|---|
| ValidationError | 入力不正 | 2 |
| AuthenticationError | 認証失敗・トークン失効・スコープ不足 | 3 |
| NotFoundError | 対象なし | 4 |
| ConflictError | 状態競合 | 4 |
| BusyError | ロック取得待ちのタイムアウト（再試行可能） | 5 |
| VersionMismatchError | CLI と GAS の API バージョン不一致（BackendError の派生） | 1 |
| BackendError | その他の実行エラー | 1 |

### 6.1 設定

- `platformdirs` のユーザー設定ディレクトリに `config.toml` を置く。プロファイルごとに、GAS の deployment ID、OAuth クライアント情報ファイルのパス、任意のタイムゾーン上書きを保存する。
- OAuth クライアント情報ファイルは、setup 時に設定ディレクトリへ権限0600でコピーする。
- トークンは OS キーチェーン（`keyring`）に保存する。利用できない場合は権限0600のファイルに保存する。

## 7. GAS API 契約

`scripts.run` によって呼び出す。各関数の引数は1個のオブジェクトとし、`apiVersion` を含める。

| 関数 | 引数 | 戻り値 |
|---|---|---|
| setup | timeZone, interval | バージョン、トリガー状態 |
| getDraft | draftId | Draft |
| listDrafts | query, pageToken, pageSize | items（Draft）, nextPageToken |
| schedule | draftId, sendAt | Job |
| listJobs | なし | jobs, invalidLabels |
| reschedule | draftId, sendAt, expectedLabel | Job |
| cancel | draftId, expectedLabel, force | 削除したラベル |
| scheduleAll | draftIds, sendAt | BatchResult |
| cancelAll | expectedLabels | BatchResult |
| status | なし | トリガー、実行間隔、最終実行時刻、直近の実行時間、件数 |
| doctor | fix | 診断結果 |
| teardown | なし | 削除件数 |

- 日時: 引数の `sendAt` はオフセット付き ISO 8601 とする。GAS は UTC に正規化して判定し、オフセットはラベルの表記にのみ使う。戻り値の日時は UTC とする。
- 戻り値: `{apiVersion, health: {lastRunAt, lastRunDurationMs, interval}, result}` の形とする。CLI は `health` を使って §5.2 の警告を出す。
- バージョン: メジャーバージョンが一致しない場合、GAS は VERSION_MISMATCH を返す。CLI は GAS の再デプロイを案内する。
- エラー: GAS は、`hatoq:` 接頭辞に続けて JSON（`code`、`message`、`details`）を書いたメッセージで Error を投げる。CLI は `scripts.run` の応答の `error.details[].errorMessage` からこれを解析する。接頭辞がない例外は INTERNAL とする。`code` は VALIDATION、NOT_FOUND、CONFLICT、BUSY、VERSION_MISMATCH、INTERNAL のいずれか。`scripts.run` 自体の 401/403 は AuthenticationError とする。
- listDrafts・getDraft・listJobs は、件名・宛先などのメタデータを GAS 内でまとめて取得して返す。CLI が下書きごとに `scripts.run` を呼ばずに済むようにする。
- 同じ Draft ID・日時での予約登録の再試行は冪等とする（日時は UTC に正規化して比較する）。異なる日時での重複登録は拒否する。変更・取消は expectedLabel（ラベル ID と名前の組）で競合を検知する。履歴取得 API は設けない。
- ロック: 変更系 API は ScriptLock を `waitLock`（暫定30秒）で取得し、取得できなければ BUSY を返す。読み取り系（getDraft、listDrafts、listJobs、status）はロックを取得しない。一括 API は、確認済みの Draft ID 配列、またはラベル ID と名前の組の配列を受け取る。1回の件数上限（暫定50件）を設け、単一操作と同じロックの下で再検証する。
- 内部ヘルパーは名前の末尾を `_` にして `scripts.run` から呼べないようにし、ロックを再取得しない。BatchResult は項目別 ID、結果、理由を返す。

## 8. データモデル

Draft と Job はラベルと現在の下書きから都度構築する。独立した永続化は行わない。

Draft:

```json
{
  "draftId": "r123456",
  "messageId": "18c0f3a2b4d5e6f7",
  "threadId": "18c0f3a2b4d5e6f7",
  "subject": "Meeting on Monday",
  "to": ["alice@example.com"],
  "cc": [],
  "bcc": ["bob@example.com"],
  "updatedAt": "2026-12-13T08:00:00Z",
  "job": null
}
```

Job:

```json
{
  "draftId": "r123456",
  "labelId": "Label_123",
  "labelName": "hatoq/pending/20261214T0900+0900_r123456",
  "sendAt": "2026-12-14T00:00:00Z",
  "displayOffset": "+09:00",
  "status": "pending",
  "reason": null,
  "subject": "Meeting on Monday",
  "to": ["alice@example.com"]
}
```

- `status` は `pending`、`sending`、`notify` のラベル状態に加え、一覧時に判定する `orphaned`（下書きなし）、`duplicate`（同一 Draft ID に複数のラベル）をとる。
- `reason` は notify のときの通知理由（§11）。`subject`・`to` は下書きがない場合 null とする。
- invalidLabels は `{labelId, labelName}` の配列とする。
- BatchResult は `items: [{draftId, outcome: "success" | "skipped" | "failed", reason}]` と件数の集計を持つ。

本文、添付、ハッシュ、送信済み ID、履歴は保存しない。

## 9. 日時処理

- GAS のプロジェクトタイムゾーンを UTC (`Etc/UTC`) とする。API の戻り値は UTC、ラベルは UTC オフセット付きの表記とする。
- CLI は OS のローカルタイムゾーンを実行時に取得する。`TZ` 環境変数など OS の規約に従う。現在の固定 UTC オフセットだけで将来日時を解釈しない。IANA タイムゾーン取得には `tzlocal` 等を候補とする。
- 受け付ける入力形式:
  - `YYYY-MM-DD HH:MM`（ローカル時刻）
  - ISO 8601 `YYYY-MM-DDTHH:MM[:SS]`。`Z` または `±HH:MM` のオフセットを付けてもよい
  - 相対指定 `+Nm`、`+Nh`、`+Nd`（例: `+30m`、`+2h`、`+1d`）。現在時刻に加算し、分単位に切り上げる
- オフセットなしの入力はローカル時刻と解釈する。`--tz` で IANA タイムゾーンを指定することもできる。
- 分精度とする。秒が0以外の入力は入力不正とする。
- 過去日時は拒否する。1年以上先の日時は警告する。夏時間による曖昧な時刻・存在しない時刻は、明示的なオフセット指定を要求する。
- 表示はローカル時刻、曜日、UTC オフセット、相対時間とする。JSON 出力と API は UTC とする。
- ラベルの表示用オフセットは、予約時の CLI のオフセット（`--tz` 指定時はそのタイムゾーンのオフセット）とする。
- 例: JST の `2026-12-14 09:00` は `sendAt` を `2026-12-14T09:00+09:00` として送り、ラベル `hatoq/pending/20261214T0900+0900_r123456` で登録する。Job の `sendAt` は `2026-12-14T00:00:00Z` となる。

## 10. ワーカーと状態遷移

```mermaid
stateDiagram-v2
    [*] --> pending: schedule
    pending --> pending: reschedule
    pending --> [*]: cancel
    pending --> sending: due / rename label
    sending --> [*]: success / delete label
    sending --> notify: failure, unknown, or stale
    pending --> notify: draft missing, too late, or duplicate
    notify --> [*]: notification sent / delete label
    sending --> [*]: cancel --force
    notify --> [*]: cancel --force
```

1. setup が単一の時間トリガーを冪等に登録する。間隔は 1、5、10、15、30 分から選ぶ。既定値は PoC の計測結果で決める（§16）。
2. 高速パス: ラベル一覧を1回取得する。期限到達の pending、sending、notify、未通知の不正ラベルがなければ、ロックを取得せずに終了する。トリガー実行時間のクォータ（一般アカウント90分/日、Workspace 6時間/日）を考慮し、高速パスの実行時間を最小にする。1分間隔では1日1,440回実行されるため、1回平均3.75秒で一般アカウントの上限に達する。最終実行時刻と実行時間の記録方法（PropertiesService、CacheService）は、PoC で実行時間を比べて決める。
3. 処理対象を予定時刻順に1件ずつ処理する。各件で ScriptLock を `tryLock`（短い待ち時間）で取得し、取得できなければ今回の実行を終了する。ロック取得後、ラベル ID で現在の名前を再取得して再検証する。1件の処理が終わったらロックを解放する。API の変更・取消も同じロックを使う。1件の処理中はロックを保持し続けるため、ロック下で見える sending は必ず前回までの実行の残留である。API が待つのは最長でも1件の処理時間となる。
4. 期限到達済みの予約について、Draft ID で最新の下書きを取得する。編集の有無は検査しない。下書きが存在しない場合は notify（`draft-not-found`）とする。
5. 許容遅延（暫定60分）を超えた場合は送信せず、notify（`too-late`）とする。
6. ラベルを sending にリネームしてから `Gmail.Users.Drafts.send({id: draftId}, 'me')` を実行する。
7. 成功した場合はラベルを削除する。送信履歴は保存しない。
8. 明確な失敗は `send-rejected`、結果不明は `send-unknown`、前回実行から残った sending は `stale-sending` として notify に変更する。いずれも自動再送しない。
9. notify ラベルごとに通知を送信し、成功したらラベルを削除する。通知失敗時は次回実行で通知のみ再試行する。通知が重複する可能性は許容する。
10. 新たに見つけた不正ラベルは1回だけ通知する。通知済みのラベル ID は PropertiesService に保存し、ラベルがなくなったら削除する。
11. 1回あたりの送信件数と実行時間に上限（暫定: 20件、4分）を設け、超過分は次回の実行に回す。

sending/notify ラベルは処理中の一時状態であり、履歴ではない。結果不明時は「送信されている可能性がある」と通知する。厳密な exactly-once は保証しない。Gmail UI からの同時操作は GAS ロックの対象外であり、送信開始後の取消は保証しない。予定時刻に Gmail の作成画面で下書きを開いたままにすると、送信後に自動保存で下書きが復活したり、編集途中の版が送られたりする可能性がある（§16 で検証）。この点を利用者向け文書に記載する。

## 11. 失敗通知

送信先は認証済み Gmail アカウント本人とし、Gmail API のプロフィールから取得する。元メールの宛先には送らない。送信には Advanced Gmail Service の `messages.send` を使い、`gmail.modify` 以外のスコープを要求しない。

```text
Subject: [hatoq] Scheduled send failed: Meeting on Monday

Draft ID: r123456
Subject: Meeting on Monday
Scheduled time: 2026-12-14 (Mon) 09:00 +09:00 (2026-12-14T00:00:00Z)
Reason: draft-not-found
The draft was not found. It may have been sent or deleted manually in Gmail,
or moved to Gmail's own scheduled send.
Thread: <Gmail のスレッドへのリンク>
Please check Gmail before scheduling again.
```

- 件名とスレッドへのリンクは、取得できる場合のみ含める。
- 日時は setup で保存した表示用タイムゾーンのローカル時刻と UTC を併記する。

| reason | 状況 | 本文の案内 |
|---|---|---|
| draft-not-found | 下書きが存在しない | 手動での送信・削除、Gmail 標準の送信予定への移動の可能性。送信はしていない |
| too-late | 許容遅延の超過（トリガー停止など） | 送信していない。再予約が必要 |
| send-rejected | 送信 API の明確なエラー（宛先なし・不正な宛先など） | 送信していない。下書きを確認 |
| send-unknown | タイムアウトなどで結果不明 | 送信された可能性がある。送信済みフォルダを確認 |
| stale-sending | 前回の実行が送信中に中断 | 送信された可能性がある。送信済みフォルダを確認 |
| duplicate | 同一 Draft ID に複数の予約ラベル | 送信していない |
| invalid-label | 形式が不正な hatoq ラベル（notify ラベルを経由せず直接通知） | 予約として扱っていない。`hatoq doctor` を案内 |

本文・添付ファイルを通知に含めない。成功・取消時は通知しない。送信失敗後に下書きが残っていれば保持する。Gmail API の認証失効、送信クォータ不足、トリガー停止などでは通知自体も失敗し得るため、即時通知は保証しない。通知待ちの状態とトリガーの遅れは、status と CLI の警告（§5.2）で確認できるようにする。GAS 標準のトリガー障害通知は別扱いとする。

## 12. 認証・デプロイ

- Google Cloud の標準プロジェクトを GAS と Python OAuth クライアントで共有する。GAS のプロジェクト設定で GCP プロジェクト番号を指定して紐付ける。
- GCP で Apps Script API と Gmail API を有効化し、マニフェストで Advanced Gmail Service を有効にする。
- Apps Script のユーザー設定（`https://script.google.com/home/usersettings`）で「Google Apps Script API」をオンにする。GCP 側の有効化とは別の設定である。
- OAuth 同意画面: Workspace アカウントでは内部ユーザー種別とする。一般アカウントでは外部ユーザー種別で公開ステータスを「本番環境」にし、未確認アプリのまま本人だけが使う。「テスト」のままだと Gmail スコープのリフレッシュトークンが7日で失効するため、使用しない。
- GAS を API 実行可能形式でデプロイし、アクセスを本人に限定する。CLI は deployment ID を設定に保存する。GAS の更新時は同じデプロイを新バージョンに更新する。
- OAuth デスクトップクライアントを使用する。ラベル操作、下書き送信、通知送信に `gmail.modify`、トリガー管理に `script.scriptapp` を使う。マニフェストの `oauthScopes` に明示し、実際のマニフェストに合わせる。`scripts.run` はスクリプトが使う全スコープを要求するため、Python は GAS が要求する全スコープを取得する。新バージョンでスコープが変わった場合は再認証が必要となる。
- トークンは §6.1 のとおり保存する。認証情報は Git に登録しない。
- パスワード変更、アクセスの取消、6か月間の未使用などでトークンが失効した場合は AuthenticationError とし、`hatoq setup` での再認証を案内する。
- setup と doctor は、つまずきやすい各段階（API の無効、ユーザー設定のオフ、GCP プロジェクトの未紐付け、deployment ID の誤り、スコープ不一致、トリガー未登録、同意画面がテストのまま）を個別のエラーとして判別し、対処方法を表示する。
- MVP は手動デプロイを前提とする。サービスアカウントは `scripts.run` に使用しない。

## 13. 非機能要件

- Python 3.11以上、macOS/Linux。
- トリガーは1個。時刻精度はベストエフォートとし、実行間隔とトリガーの揺らぎの分だけ遅れ得る。
- 以下のクォータを考慮する。トリガー合計実行時間（一般アカウント90分/日、Workspace 6時間/日）、1回の実行時間6分、トリガー数20個/ユーザー/スクリプト、Gmail の送信上限、ラベル数上限。status は直近の実行時間と1日あたりの推定合計を表示する。
- アプリケーション独自の送信履歴を保存しない。プラットフォーム標準ログや Gmail の送信済みメールは対象外。
- ログに本文、添付、認証情報を含めない。外部事業者へのメールデータ転送を必要としない。

## 14. リポジトリ構成

```text
hatoq/
  pyproject.toml
  README.md
  LICENSE
  docs/spec.md
  docs/setup.md
  src/hatoq/
    __init__.py
    cli.py
    client.py
    auth.py
    config.py
    errors.py
    models.py
    datetime_utils.py
  gas/
    appsscript.json
    api.gs
    worker.gs
    labels.gs
    notification.gs
  tests/unit/
  tests/gas/
  tests/integration/
```

- 依存の候補: argparse、google-api-python-client、google-auth-oauthlib、tzlocal、keyring、platformdirs、pytest、clasp。
- GAS のラベル解析と状態遷移の判定は、GAS のグローバルに依存しない純粋関数とし、Node.js のテストランナーで単体テストする（`tests/gas/`）。
- ライセンスは MIT（暫定）。

## 15. テスト・受入基準

| ケース | 期待結果 |
|---|---|
| 正常予約・PC終了 | GAS が指定時刻以降に送信、ラベル削除、通知なし |
| HTML・添付・Cc/Bcc・返信 | 最新の下書きの内容とスレッドを維持 |
| 送信メールの Date ヘッダー | 送信時刻である（§16 の検証結果による） |
| 予約後の編集 | 編集後の内容を送信 |
| 同一スレッド内の複数 Draft | Draft ID ごとに独立して処理 |
| 下書きのみのスレッド | ラベル付与不可でもラベルリソースで予約可能 |
| 重複登録 | 同一日時は冪等、異なる日時は拒否 |
| 日時変更・取消 | ラベル変更・削除、下書き保持 |
| 宛先なしの下書き | 単一予約は警告と確認、一括予約は対象外 |
| 一括予約 | 一致する未予約・宛先ありの下書きのみ同一時刻に登録、既存予約は不変、`--all` は件数入力で確認 |
| 一括取消 | pending のみ削除、全下書きと sending/notify を保持 |
| 一括操作の競合・部分失敗 | 確認済み対象のみ処理、項目別結果、成功分を保持 |
| 一括操作の対象0件・dry-run | 正常終了、変更なし |
| 非対話実行 | TTY なし・`--yes` なしで終了コード2、確認を待たない |
| 下書き削除・送信拒否 | 本人に理由付きの失敗通知、履歴なし |
| API タイムアウト・中断 | 自動再送なし、結果不明通知 |
| 通知失敗 | 通知待ちラベル保持、通知のみ再試行 |
| 同時ワーカー・API 操作 | 1件単位のロックで二重処理を防ぎ、API の待ちは1件の処理時間以内 |
| ロック取得待ちのタイムアウト | 終了コード5、変更なし |
| 異なるローカルタイムゾーン | 同一 UTC 時刻を適切に変換、ラベルは予約時のオフセットで表記 |
| 過去日時・夏時間・秒指定 | 不正・曖昧な時刻を拒否 |
| 重複ラベル | 自動送信せず、期限到達時に通知 |
| 不正ラベル | 自動送信せず、1回だけ通知、CLI で警告、`doctor --fix` で削除 |
| トリガー停止 | CLI が最終実行時刻の遅れを警告、許容遅延の超過分は送信せず通知 |
| トリガー実行時間 | 予約なし・予約ありの各状態で、1日の合計がクォータの目標割合以下（目標値は PoC で決定） |
| 認証から8日後 | 予約送信と CLI 操作が成功 |
| API バージョン不一致 | VERSION_MISMATCH となり再デプロイを案内 |
| teardown | トリガーと hatoq ラベルを削除、下書きは保持 |

単体テストは API をモックし、GAS の純粋関数は Node.js でテストする。結合テストは専用アカウントと自分宛てのメールで行う。

## 16. ロードマップと検証課題

1. PoC: 以下を実機で確認する。
   - ラベルの作成・付与・リネーム・削除、ラベル名に使う文字（`+`、`_`、`-`）と長さ、親ラベルによるネスト表示、ラベル色
   - 下書き編集時の Draft ID の維持、編集による下書きメッセージのラベル消失、下書きのみのスレッドへの付与
   - `drafts.send` で送ったメールの Date ヘッダーが送信時刻になるか、下書きの保存時刻のままか
   - 予定時刻に作成画面で下書きを開いていた場合の挙動
   - `scripts.run` 経由で作成したトリガーが、エディタでの承認なしに動作するか
   - OAuth（本番公開の未確認アプリでのトークン有効期間）
   - 高速パスと送信時の実行時間、および実行間隔ごとの1日あたりの合計
   - 失敗通知
2. MVP: ラベルベースの予約、CLI/Python API、ワーカー、通知、診断、テスト、セットアップ文書。
3. OSS 公開: パッケージング、CI、ライセンス、セキュリティ文書。
4. 拡張: 自然言語日時、MCP、Web UI、自動デプロイ。

クォータが不足する場合の代替案として、次回の期限時刻に張る単発トリガー（`at()`）と、間隔の長い定期トリガーの併用を検討する。単一トリガーの要件の見直しを伴う。

未決定・暫定事項: 名称、MIT ライセンス、ラベルの具体的な形式、トリガー間隔の既定値（1分または5分）、60分の許容遅延、1回あたりの処理上限、一括 API の件数上限、ロックの待ち時間、ラベル色、通知の再試行方針。実装・実機検証は未実施。特にラベル付与の制約と、ラベルリソースを予約の正本にする方式を PoC で確認する。

## 17. 参考資料

- [GmailSendLater](https://github.com/devietti/GmailSendLater)
- [easy-gmail-scheduler](https://github.com/RayBB/easy-gmail-scheduler)
- [gmail-email-scheduler](https://github.com/acosoi/gmail-email-scheduler)
- [Gmail API: Manage labels](https://developers.google.com/workspace/gmail/api/guides/labels)
- [Gmail API: drafts.list](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.drafts/list)
- [Gmail API: drafts.send](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.drafts/send)
- [Apps Script API: Execute functions](https://developers.google.com/apps-script/api/how-tos/execute)
- [Advanced Gmail Service](https://developers.google.com/apps-script/advanced/gmail)
- [Apps Script quotas](https://developers.google.com/apps-script/guides/services/quotas)
- [Apps Script installable triggers](https://developers.google.com/apps-script/guides/triggers/installable)
- [Using OAuth 2.0: Refresh token expiration](https://developers.google.com/identity/protocols/oauth2#expiration)
