# e-Gov Public Comment RSS Collector

日本語 | [English](README.en.md)

[e-Govパブリック・コメント](https://public-comment.e-gov.go.jp/)が配信するRSSの案件情報をローカルのデータベース（SQLite）に保存するPython CLIです。

e-Govパブリック・コメント：[RSS一覧](https://public-comment.e-gov.go.jp/contents/help/guide/rss.html) / [RSSフィードについて](https://public-comment.e-gov.go.jp/contents/service-policy/rssfeed.html) / [利用規約](https://public-comment.e-gov.go.jp/contents/terms)

## 環境構築

動作環境：Python 3.11+。レポジトリのルートで実行してください。

Windows（PowerShell）:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

macOS / Linux:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

## 使い方

Windows（PowerShell）:

```powershell
.\.venv\Scripts\python.exe src sync
.\.venv\Scripts\python.exe src list
```

macOS / Linux:

```sh
.venv/bin/python src sync
.venv/bin/python src list
```

`sync` は意見募集・結果公示のRSSを取得します。収集対象はRSSの配信項目です。

> e-Govパブリック・コメントのWebページ（案件一覧・詳細ページ）からデータを収集するプログラムは、このレポジトリには含まれていません。

### 定期実行の例

毎日9時に定期実行する設定例です。レポジトリの保存先を Windows では `C:\egov-public-comment-rss-collector`、macOS / Linux では `/path/to/egov-public-comment-rss-collector` と仮定しています。実際の保存先に置き換えてください。

Windows（タスクスケジューラ）:

「基本タスクの作成」でトリガーを毎日9時、操作を「プログラムの開始」に設定します。

| 項目 | 設定値 |
|---|---|
| プログラム/スクリプト | `C:\egov-public-comment-rss-collector\.venv\Scripts\python.exe` |
| 引数の追加 | `src sync` |
| 開始（作業ディレクトリ） | `C:\egov-public-comment-rss-collector` |

macOS / Linux（cron）:

`crontab -e` で次の行を追加します。

```cron
0 9 * * * cd "/path/to/egov-public-comment-rss-collector" && .venv/bin/python src sync
```

### コマンド

仮想環境のPythonで `src` に続けて指定します。`ID` は案件番号、`SOURCE_ID` は取得原本の識別番号です。

| コマンド | 説明 |
|---|---|
| `sync` | 案件情報の収集・更新 |
| `list` | 案件一覧（既定100件、`--limit N` で変更） |
| `show ID` | 案件情報をJSONで表示 |
| `export ID export` | 案件情報の書き出し |
| `csv export/csv` | 最新の案件情報・リンクのCSV出力 |
| `sources --id ID` | 案件の取得原本の一覧 |
| `source SOURCE_ID export` | 取得原本の書き出し |
| `status` | 収集状況 |
| `pending --errors` | 詳細・資料取得キューのエラー（詳細・資料情報がある場合） |
| `logs` | 実行履歴 |
| `verify` | データベースの整合性検証 |
| `backup data/backup.sqlite3` | データベースのバックアップ |
| `--help` | コマンドの一覧 |
| `--version` | バージョンの表示 |

データベースの既定パスは `data/pcm.sqlite3` です。各サブコマンドの後に `--db PATH` を指定できます。

### CSV出力

Windows（PowerShell）:

```powershell
.\.venv\Scripts\python.exe src csv export/csv
```

macOS / Linux:

```sh
.venv/bin/python src csv export/csv
```

次のCSVを出力します（UTF-8 BOM付き）。

| ファイル | 内容 |
|---|---|
| `cases.csv` | 統合案件情報 |
| `rss.csv` | RSS取得情報 |
| `pages.csv` | 詳細ページ取得情報 |
| `documents.csv` | 資料リンク |
| `references.csv` | 参照リンク |

CSVは取得値をそのまま出力します。Excelでは直接開かず、「データ」→「テキストまたはCSVから」で読み込み、データ型の検出を行わず全列をテキスト型に設定してください（数式としての解釈を避けるため）。

### 保存済みRSSの再解析

保存済みRSSの解析情報を再生成する場合は、同期を停止して次を実行します。元のデータベースは変更しません。

Windows（PowerShell）:

```powershell
.\.venv\Scripts\python.exe scripts/reparse_rss.py data/pcm.sqlite3 data/reparsed.sqlite3
```

macOS / Linux:

```sh
.venv/bin/python scripts/reparse_rss.py data/pcm.sqlite3 data/reparsed.sqlite3
```

新しいデータベースは `--db data/reparsed.sqlite3` で指定できます。

## 開発

Windows（PowerShell）:

```powershell
$env:PYTHONPATH = 'src;tests'
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

macOS / Linux:

```sh
PYTHONPATH=src:tests .venv/bin/python -m unittest discover -s tests
```

[仕様](docs/spec.md)

## ライセンス

[MIT](LICENSE)
