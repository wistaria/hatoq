# hatoq

[![CI](https://github.com/wistaria/hatoq/actions/workflows/ci.yml/badge.svg)](https://github.com/wistaria/hatoq/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Google Apps Script](https://img.shields.io/badge/Google%20Apps%20Script-4285F4?logo=google&logoColor=white)](https://developers.google.com/apps-script)
[![Node.js 18+ for tests](https://img.shields.io/badge/Node.js%20%28tests%29-18%2B-339933?logo=nodedotjs&logoColor=white)](docs/development.md)
[![Author](https://img.shields.io/badge/author-Synge%20Todo-blue)](https://github.com/wistaria)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Write now, send when you choose

Gmail に保存済みの下書きを、CLI または Python から送信予約できます。予約情報は専用の Gmail ラベルに保存します。自分の Google Apps Script（GAS）が予定時刻以降に Draft ID で最新の下書きを送るので、予約後は PC を終了できます。Gmail 標準の「送信予定」には表示されません。

**0.1.0** は個人用の初版です。macOS または Linux、Python 3.11 以上を使います。実際の Gmail での動作・所要時間は未検証です。まず専用のアカウントと自分宛ての下書きで試してください。

## はじめる

リポジトリのルートでインストールし、[初期設定ガイド](docs/setup.md) に沿って自分の GAS とデスクトップ用 OAuth クライアントを設定します。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
hatoq setup
hatoq doctor
hatoq drafts
```

トリガーが未登録の場合は GAS エディタで `installTrigger_` を実行します。`hatoq doctor` と `hatoq status` でトリガーと最終実行時刻を確認してください。

## 予約する

例の `r123456` は `hatoq drafts` に表示された ID に置き換えます。一意な先頭部分でも指定できます。

```bash
hatoq drafts --query 'to:alice@example.com' --json
hatoq schedule r123456 --at +2h --dry-run
hatoq schedule r123456 --at +2h
hatoq drafts --scheduled
hatoq reschedule r123456 --at '2030-12-14 09:00' --tz Asia/Tokyo
hatoq cancel r123456
```

- `--at` は分単位の未来の日時です。ローカル日時、`2030-12-14T00:00Z`、`2030-12-14T09:00+09:00`、`+30m`、`+2h`、`+1d` を使えます。相対指定は経過時間を加えて次の分境界まで切り上げます。夏時間で曖昧または存在しない現地時刻にはオフセットが必要です。
- 表示・ラベルの時刻には `--tz`、プロファイルの設定、OS のタイムゾーンの順で適用します。明示したオフセットは送信する瞬間を決めます。API の戻り値と JSON の日時は UTC です。
- 確認には通常 `y` を入力します。単一の通常取消は即座に実行し、下書きを保持します。`cancel DRAFT --force` は送信中や通知待ちのラベルも削除します。処理済みのメールは取り消せません。
- 変更前の確認には `--dry-run`、確認を省くには `--yes` を使います。非対話の変更と `--json` での変更にはいずれかが必要です。診断は標準エラーに出ます。

## 一括操作

```bash
hatoq schedule --query 'label:outbox' --at +1d --dry-run
hatoq schedule --query 'label:outbox' --at +1d
hatoq cancel --query 'label:outbox' --dry-run
hatoq cancel --all --dry-run --json
```

`--query` は Gmail 検索式です。`--all` は全件を対象とし、確認には対象件数を入力します。予約済み、宛先なし、重複、不正なラベルに関連する下書きは一括予約から除外します。一括取消は送信待ちだけが対象です。`--all` では孤立した送信待ちも取り消せます。重複した予約は一部だけ消すと意図しない送信につながるため、競合として扱います。

確定した対象を50件ずつ処理し、途中の競合はスキップします。成功した分は維持されます。終了コードは成功が 0、実行エラー・部分失敗が 1、入力エラーが 2、認証エラーが 3、対象なし・競合が 4、一時的エラーが 5 です。一括操作は当初の対象が0件でも成功します。

## Python API

```python
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from hatoq import Scheduler

scheduler = Scheduler(profile="default")
for draft in scheduler.list_drafts(query="to:alice@example.com"):
    print(draft.draft_id, draft.subject, draft.job)

at = (datetime.now(ZoneInfo("Asia/Tokyo")) + timedelta(hours=2)).replace(second=0, microsecond=0)
job = scheduler.schedule("r123456", at)
changed = scheduler.reschedule(job.draft_id, at + timedelta(hours=1), expected_label=job.label)
scheduler.cancel(changed.draft_id, expected_label=changed.label)
```

Python API は対話確認を行いません。送信予定にはタイムゾーン付きの `datetime` を渡します。`list_jobs()` で予約を取得し、`scheduler.invalid_labels` で不正ラベルを確認できます。

`schedule_all(at, query=...)` と `cancel_all(query=...)` は検索条件を省略すると全件が対象です。確認用に `plan_schedule(query)` または `plan_cancel(query)` を呼べます。確認した `plan.targets` からそれぞれ `draft_ids=[d.draft_id for d in plan.targets]` または `expected_labels=[j.label for j in plan.targets]` を渡すと対象を固定できます。結果の `BatchResult` は `items` と `success`、`skipped`、`failed` の件数を持ちます。分割処理中の例外では `partial_result` から処理済みの項目を取得できます。

## 送信前に知っておくこと

- 本文、添付、返信スレッドは再構築しません。予約後の編集は送信内容に反映されます。送信前に Gmail の作成画面を閉じてください。開いたままだと編集途中の版が送られたり、自動保存で下書きが復活したりする可能性があります。
- ラベルの名前と存在が予約を決めます。スレッドからラベルを外しても取り消せません。下書きに表示されない場合もあります。`hatoq/` 配下は予約専用です。Gmail からの直接編集や、送信開始後の取消には競合の可能性があります。
- 実行間隔は既定5分で、配信時刻には揺らぎがあります。60分を超えて遅れた予約は送信しません。1回の上限は通知を含む送信試行20件、実行時間4分です。同時刻の予約は順に処理します。
- 失敗や不整合は本人に通知します。結果不明・中断時の自動再送はありません。再予約の前に Gmail の送信済みを確認してください。通知自体が失敗した場合は次回以降に通知を再試行します。通知の重複や遅延があり得ます。
- `hatoq status` で最終実行時刻、実行時間の推定日計、通知待ち・不整合の件数を確認できます。設定や削除については [初期設定と診断](docs/setup.md) を参照してください。

## 関連ドキュメント

[仕様書](docs/spec.md) · [開発とテスト](docs/development.md) · [実機での確認項目](docs/setup.md#実機での確認項目)

## ライセンス

hatoq は [MIT ライセンス](LICENSE) のもとで公開しています。

Copyright (c) 2026 Synge Todo
