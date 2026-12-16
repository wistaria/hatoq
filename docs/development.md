# 開発とテスト

Python 3.11 以上と Node.js 18 以上を用意します。Node.js は GAS の単体テストと Python から GAS を呼び出すローカル結合テストに使います。

## 開発環境の準備

リポジトリのルートで仮想環境を作成し、テスト用の依存パッケージと一緒に hatoq を編集可能モードでインストールします。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
```

## テストと静的チェック

テストには Google の認証情報は不要です。ローカル結合テストでは実際の `.gs` ファイルを読み込み、Google 側のサービスをメモリ上のモックに置き換えています。

```bash
python -m pytest
node --test tests/gas/*.test.js
ruff check src tests
ruff format --check src tests
```

実際の Gmail での動作確認については、[初期設定ガイドの実機での確認項目](setup.md#実機での確認項目) を参照してください。

## GitHub Actions

[CI](../.github/workflows/ci.yml) は `main` への push とプルリクエストで実行されます。[Actions 画面](https://github.com/wistaria/hatoq/actions/workflows/ci.yml) から手動でも実行できます。

Ubuntu では Python 3.11 と 3.14、macOS では Python 3.14 を使用します。どの環境でも Node.js 24 をセットアップし、パッケージのインストール、Ruff のチェック、GAS と Python のテスト、ローカル結合テストを実行します。
