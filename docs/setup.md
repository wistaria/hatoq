# 初期設定と診断

hatoq 0.1.0 は、自分が所有する GAS プロジェクトとデスクトップ用 OAuth クライアントを使います。Gmail、Cloud、Apps Script、CLI の認証には同じアカウントを使ってください。トリガーは作成者の権限で実行されます。最初の検証には専用の Google アカウントと自分宛てのメールを使います。

## 1. CLI のインストール

macOS または Linux で Python 3.11 以上を用意します。リポジトリのルートで実行します。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
hatoq --version
```

別のターミナルから使うときは再び `source .venv/bin/activate` を実行します。`uv` を使う場合はリポジトリのルートから `uv tool install .` でもインストールできます。

wheel からインストールした場合も、GAS ファイルとこのガイドを同梱しています。インストール先の Python で次のコマンドを実行すると、`gas/` と `docs/` のあるディレクトリが分かります。

```bash
python -c 'import sysconfig; print(sysconfig.get_path("data") + "/share/hatoq")'
```

## 2. Google Cloud と OAuth

1. [Google Cloud コンソール](https://console.cloud.google.com/) でこの用途のプロジェクトを作成し、数字だけの **プロジェクト番号** を控えます。GAS と Python はこの [標準 Cloud プロジェクト](https://developers.google.com/apps-script/guides/cloud-platform-projects) を共有します。
2. 同じプロジェクトの API ライブラリで [Apps Script API](https://console.cloud.google.com/apis/library/script.googleapis.com) と [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com) を有効にします。
3. Google Auth Platform でアプリ名、サポートメール、連絡先を設定します。組織内の Workspace で利用できる場合は対象を「内部」にします。個人の Gmail では「外部」を選び、公開ステータスを「本番環境」にし、本人だけで使用します。「テスト」のままではこの権限の [更新トークンは7日で失効](https://developers.google.com/identity/protocols/oauth2#expiration) します。
4. データアクセスの設定で下記の2つのスコープを指定します。マニフェストと Python はこの両方を要求します。
5. クライアントに「デスクトップ アプリ」を追加し、OAuth クライアントの JSON をダウンロードします。リポジトリの外に保管します。サービスアカウントは使用できません。

| スコープ | 用途 |
| --- | --- |
| `https://www.googleapis.com/auth/gmail.modify` | ラベル操作、下書きの参照と送信、本人への通知 |
| `https://www.googleapis.com/auth/script.scriptapp` | トリガーの確認と管理 |

[Apps Script のユーザー設定](https://script.google.com/home/usersettings) にも「Google Apps Script API」のスイッチがあります。仕様書の手順ではオンにします。Cloud 側の API 有効化とは別で、[Google の説明](https://developers.google.com/apps-script/api/how-tos/enable) によるとデプロイ済み関数の実行だけならスクリプトプロジェクトへのアクセス許可は不要です。手動デプロイで `scripts.run` のみを利用する場合、このスイッチを変更せずに試すこともできます。

## 3. GAS の手動デプロイ

1. [Apps Script](https://script.google.com/home) で独立した新しいプロジェクトを作ります。プロジェクト設定で Google Cloud プロジェクトを変更し、手順2の **プロジェクト番号** を入力します。
2. プロジェクト設定で「appsscript.json」マニフェスト ファイルをエディタで表示する設定を有効にし、内容を [gas/appsscript.json](../gas/appsscript.json) で置き換えます。Gmail v1 の拡張サービス、V8、`Etc/UTC`、実行権限 `MYSELF` を使用します。
3. [gas/](../gas/) の `api.gs`、`drafts.gs`、`labels.gs`、`notification.gs`、`setup.gs`、`worker.gs` をそれぞれスクリプトファイルとして同じプロジェクトにコピーして保存します。既定の空の関数は不要です。
4. 「デプロイ」→「新しいデプロイ」から [API 実行可能形式](https://developers.google.com/apps-script/api/how-tos/execute) を選び、アクセスできるユーザーを自分だけに限定してデプロイします。
5. 「デプロイを管理」で **デプロイ ID** を控えます。[scripts.run の呼び出し](https://developers.google.com/apps-script/api/reference/rest/v1/scripts/run) に使うのはこの ID です。プロジェクト設定に表示されるスクリプト ID とは異なります。

コードを更新するときは、同じデプロイを編集して新しいバージョンを選びます。スコープを変更した場合は `hatoq setup` で再認証してください。トリガーが実行するプロジェクト側のコードと、API が実行するデプロイのバージョンを揃えてください。

## 4. 認証とトリガーの登録

初回はブラウザを起動できる環境で `hatoq setup` を実行し、ID とファイルのパスを入力します。引数で渡す場合は次のように指定します。

```bash
hatoq setup --deployment-id 'YOUR_DEPLOYMENT_ID' \
  --client-secret "$HOME/Downloads/client_secret.json" \
  --tz Asia/Tokyo --interval 5
```

- ブラウザで自分のプロジェクト名、アカウント、要求権限を確認し、両方の権限を許可します。未確認アプリの警告が出た場合は、自分で作成して内容を確認したプロジェクトであることを確かめます。
- `setup --dry-run` ではローカルの入力だけを検証します。ブラウザ認証、ファイルの保存、GAS への接続は行いません。
- `setup` は親ラベル `hatoq`、`hatoq/pending`、`hatoq/sending`、`hatoq/notify` と通知用タイムゾーンを設定します。`--tz` 指定時は CLI の既定タイムゾーンとしても保存します。省略時は既存の設定または OS のタイムゾーンを使います。実行間隔には 1、5、10、15、30 分を指定でき、既定値は5分です。
- **「トリガーの設定が未完了」と表示された場合**、GAS エディタ上部の関数一覧で `installTrigger_` を選択し、「実行」を押して権限を承認します。これで保存した間隔の `runWorker_` トリガーを登録できます。手作業で別のトリガーを追加する必要はありません。

[Apps Script API の制約](https://developers.google.com/apps-script/api/how-tos/execute#limitations) により、API 経由でのトリガー作成は保証されません。未登録、複数登録、間隔の変更待ちの場合は `setup` が終了コード 1 を返し、JSON の `needsTriggerInstall` が true になります。既存のトリガーがあれば新しいものの作成に成功するまで維持します。間隔を変更する際も `hatoq setup --interval 10` のように再設定し、必要に応じてエディタから `installTrigger_` を実行します。

```bash
hatoq doctor
hatoq status
hatoq drafts --scheduled
```

`doctor` で親ラベル、タイムゾーン、トリガーが正常なことを確認します。`status` でトリガーが1個で、設定した間隔をしばらく過ぎたあとに最終実行時刻が更新されることを確かめてください。推定日計は直近の所要時間を1日の実行回数で換算した目安です。[Google のトリガー合計実行時間の上限](https://developers.google.com/apps-script/guides/services/quotas) は一般アカウントで1日90分、Workspace で6時間です。頻繁なトリガーや多数の同時予約はクォータを消費します。

## 5. 設定と認証情報の保管

`platformdirs` のユーザー設定ディレクトリを使います。Linux では通常 `~/.config/hatoq/`、macOS では `~/Library/Application Support/hatoq/` です。

- `config.toml` の `[profiles.default]` に `deployment_id`、`client_secret`（コピーのパス）、任意の `time_zone` を保存します。`--profile` で対象の設定を指定します。
- OAuth クライアント情報は `client.default.json` に権限 0600 でコピーします。トークンは OS のキーチェーンに保存し、利用できないときは `token.default.json` に権限 0600 で保存します。ダウンロードした元の JSON の管理は利用者が行います。
- 認証情報を Git に追加しないでください。CLI の一覧や JSON には宛先や件名が含まれます。出力先・共有先にも注意してください。

## 診断と復旧

| 症状 | 確認方法・対処 |
| --- | --- |
| API が無効 | 対象プロジェクトの Apps Script API、Gmail API、GAS の拡張 Gmail サービスを確認します。 |
| 401、トークン失効、スコープ不足 | 同意画面の公開ステータスとマニフェストを確認し、`hatoq setup` で再認証します。パスワード変更、権限の取消、長期未使用でも更新できなくなることがあります。 |
| 403、権限不足 | OAuth クライアントと GAS の Cloud プロジェクト番号、デプロイのアクセス範囲、認証アカウント、Apps Script ユーザー設定を確認します。 |
| デプロイが見つからない、バージョン不一致 | デプロイ ID と形式を確認し、コードとマニフェストを更新して新バージョンをデプロイします。 |
| トリガーが未登録・停止、最終実行が古い | GAS の「実行数」と「トリガー」で認証・クォータ・停止を確認し、必要なら `installTrigger_` を実行します。親ラベルがないときは `hatoq setup` で作成します。 |
| `orphaned` | 下書きが既にありません。手動送信・削除・Gmail 標準の送信予定を確認し、不要な予約は `hatoq cancel DRAFT` で取り消します。 |
| `duplicate` | 自動送信は停止します。最初の予定時刻で失敗通知の対象になります。片方のラベルだけを消すと残った予約が有効になり得ます。 |
| 不正なラベル | `hatoq doctor --fix --dry-run` で一覧を確認し、不要なら `hatoq doctor --fix` を実行します。対象は形式が不正な専用ラベルです。 |
| `notify`、`send-unknown`、`stale-sending` | 送信済みを確認してください。通知は再試行されます。宛先への自動再送は行いません。`cancel DRAFT --force` は状態ラベルを削除します。 |
| 送信待ちが長く続く | 60分を超える遅延では送信を見送り、本人に通知します。必要ならトリガー復旧後に予約し直します。 |

Google のエラー情報が複数の原因で共通の場合、CLI は確認候補を表示します。OAuth 同意画面の公開ステータスはこの権限では自動判定できません。Cloud コンソールで確認してください。メール通知も認証やクォータの影響を受けるため、通知が来ない場合は `status` を確認します。

## 解除

```bash
hatoq teardown --dry-run
hatoq teardown --purge
```

実行すると、すべての予約、専用の親・子ラベル、不正ラベル、トリガー、GAS 側の hatoq 設定を削除します。下書きは保持します。`--purge` を付けると対象プロファイルの設定・認証情報も削除します。トリガーが残った場合はローカル設定を維持するので、GAS エディタで `removeTrigger_` を実行してから同じコマンドを再実行します。Cloud プロジェクト、デプロイ、OAuth クライアント、Google アカウント上の同意は別途管理します。

## 実機での確認項目

自動テストはローカルのモックを利用します。次の項目は専用アカウントでの確認が必要です。

1. 宛先を自分のみにした HTML・添付・返信の下書きを作ります。`hatoq drafts` で ID を確認し、`hatoq schedule DRAFT --at +15m --dry-run` で予定を確認します。
2. 同じ内容で `--dry-run` を外して予約し、ラベル名・色・階層とスレッドへの表示を確認します。変更、取消、再予約を試し、下書きが保持されるか調べます。
3. 予約後に編集し、保存と Draft ID を確認して作成画面を閉じます。CLI を終了し、予定時刻以降に最新の内容、添付、宛先、返信先スレッド、Date ヘッダー、ラベル削除を確認します。作成画面を開いた状態の試験は自動保存による復活や編集中の送信に注意します。
4. 別のテスト用下書きを予約後に削除し、予定時刻以降に本人へ `draft-not-found` が届くか確認します。
5. 予約なし・予約ありで `hatoq status` と Apps Script の実行記録を調べ、間隔ごとの所要時間を比較します。認証から8日以上経った時点でも CLI とトリガーが動作することを確認します。
