# Slack 監視 App（lecture_slack_inspection）

松尾・岩澤研究室の講座・コミュニティの Slack で、参加規約に反する投稿を LLM で検知して運営に通知し、運営が承認すると投稿者に警告を送る仕組みです。AWS 上の 6 つの Lambda（Python 3.12、コンテナ）を AWS CDK で構築しています。

- 判定の対象: 4 つの規約から抜き出した禁止事項 31 条文（`lambda/common/data/articles.json`）と、ワークスペースごとのローカルルール（Notion の条文マスタ DB）
- 判定方式: 環境変数 `DETECTION_MODE` で切り替え（`decisions`／`luna`／`llm_score`／`auto`。詳細は下の「違反検知の方式」）
- 既知の課題: `docs/requirements/issues.md`（ISS-01〜34）

---

## ディレクトリ構成

```
lecture_slack_inspection/
├── .github/                 # GitHub Actions・Issue / PR テンプレート
│   └── workflows/           # test_lambda.yml（pytest）・cdk-synth.yml・deploy.yml（手動デプロイ）
├── contracts/               # テスト用の契約データ
│   ├── schemas/             # JSON スキーマ（警告ボタンの value）
│   └── fixtures/            # Slack のイベント・ボタン押下の JSON
├── docs/                    # 設計・仕様のドキュメント
│   ├── requirements/        # 現行システム・要件・決定事項・既知の課題（issues.md）
│   └── research/            # 判定モデル移行の調査メモ
├── evals/                   # 違反検知の評価（promptfoo）
│   └── promptfoo/           # 評価設定・プロバイダー・データ変換・集計
├── infra/                   # AWS CDK インフラ定義（Python）
│   ├── stacks/              # CDK スタック（infra_stack.py）
│   └── tests/               # CDK のテスト（古い。CI では実行しない）
├── lambda/                  # Lambda アプリケーション
│   ├── app_inspect/         # 投稿検査・違反判定（Events API）
│   ├── app_alert/           # 管理者の承認ボタン（Interactivity）
│   ├── app_remind/          # リマインド・期限超過の処理（定期実行）
│   ├── app_batch/           # 過去投稿の一括スキャン（手動実行）
│   ├── app_oauth/           # ワークスペースのインストール（OAuth）
│   ├── app_admin/           # OAuth 許可リストの管理
│   ├── common/              # 共通モジュール・条文データ
│   ├── Dockerfile           # Lambda コンテナ定義（全 Lambda で共通）
│   └── requirements.txt     # Lambda の実行時の依存
├── tests/                   # テストコード
│   ├── conftest.py          # pytest の設定・フィクスチャ
│   ├── unit/                # ユニットテスト
│   ├── integration/         # 連携テスト・契約検証
│   └── repro/               # 既知の課題（ISS-xx）の現在の動きを固定するテスト
├── CLAUDE.md                # Claude Code 向けのリポジトリ案内
├── requirements.txt         # テスト用の依存（pytest などを含む）
└── README.md                # 本ファイル
```

---

## Lambda アプリケーション一覧

| Lambda | 役割 | トリガー |
|--------|------|----------|
| `app_inspect` | 投稿検査・違反判定 | Slack Events API（`POST /slack/events`） |
| `app_alert` | 警告通知（承認・対応不要・再警告・対応終了のボタン） | Slack Interactivity（`POST /slack/interactions`） |
| `app_remind` | リマインド・期限超過の処理 | EventBridge のスケジュール（既定 5 分ごと） |
| `app_batch` | 過去投稿の一括スキャン | 手動実行（`aws lambda invoke`。`team_id`・`channel_id` を指定） |
| `app_oauth` | ワークスペースのインストール | Slack OAuth（`GET /slack/oauth/start`・`/callback`） |
| `app_admin` | OAuth 許可リストへの追加 | `POST /admin/oauth-allowlist`（IAM 認証） |

全 Lambda が 1 つの `lambda/Dockerfile` を使い、CDK のビルド時に他のアプリのディレクトリを除いてイメージを作ります。

---

## 違反検知の方式

`app_inspect/handler.py` → `services/inspection_flow.py` → `services/moderation.py` → `services/violation_detector.py` の順に呼ばれます。どの方式でも、全条文とローカルルールを LLM に渡します。

| `DETECTION_MODE` | 判定の流れ | 使うプロンプト（`services/data/prompts/`） |
|---|---|---|
| `decisions`（現在の本番） | OpenAI の Decisions API で「警告すべきか」の確率 P(warn) と条文の確率を出し、P(warn) ≥ 0.5 なら上位 3 条文から 1 つを選ぶ。Decisions API が失敗したら `luna` の経路に切り替える | `judge_decision.txt`・`article_guide.txt`・`judge_article.txt` |
| `luna`（経路 B） | Chat Completions で warn／safe と条文の候補 3 つを出し、warn なら候補から 1 つを選ぶ | `judge_decision.txt`・`article_guide.txt`・`judge_decision_chat_output.txt`・`judge_article.txt` |
| `llm_score`（旧方式） | 違反スコア 0〜100 を出し、51 以上を違反とする | `judge_violation.txt`・`judge_violation.response_format.json` |
| `auto`（既定） | 判定モデルが `gpt-4o-mini` なら `llm_score`、それ以外なら `decisions` | — |

判定の段で失敗すると、例外にはならず「違反なし」として扱われます（判定理由は `LLM判定エラー` で始まる。ISS-01）。

---

## 詳細ディレクトリ

### `contracts/`
テストで使う契約データ。仕様書（Block Kit・Lambda の入力）は `docs/` にあります。

| ディレクトリ | 説明 |
|-------------|------|
| `schemas/` | JSON スキーマ（警告ボタンの value の検証） |
| `fixtures/` | テスト用 JSON（Events API の投稿、承認・対応不要のボタン押下、ボタンの value） |

### `docs/`

| ファイル・ディレクトリ | 説明 |
|-------------|------|
| `aws_architecture.md` | AWS 構成と復旧手順 |
| `system_architect.md` | システム構成 |
| `alert_blockkit.md` | 通知メッセージ（Block Kit）の仕様 |
| `lambdaA_input_event.md`・`lambdaB_input_interactivity.md` | Lambda の入力（Events API・Interactivity） |
| `notion_db_schema.md` | Notion の DB スキーマ |
| `regression_checklist.md` | 回帰確認のチェックリスト |
| `requirements/` | 現行システム・要件・決定事項・既知の課題（`issues.md`） |
| `research/` | 判定モデル移行の調査（単価・設計） |

### `evals/`
本番の判定コード（`ViolationDetector`）をそのまま promptfoo から呼んで、言語別の取りこぼし・誤検知・判定時間・費用などを測ります。プロンプトだけでなく判定の処理全体が評価の対象です。手順と指標は `evals/README.md` を参照してください。

| ファイル | 説明 |
|----------|------|
| `promptfoo/promptfooconfig.yml` | 評価の設定（プロバイダー・アサーション） |
| `promptfoo/provider.py`・`harness.py` | 判定の呼び出し・記録・再試行・費用の計算 |
| `promptfoo/load_dataset.py` | データセット（CSV／JSONL）→ テストケース（YAML） |
| `promptfoo/summarize.py` | 結果 → 言語別の指標 |

評価用データセットと結果（`promptfoo/datasets/`・`promptfoo/output/`）はリポジトリに含めません。

### `infra/`
AWS インフラ（CDK）。コマンドは `npx aws-cdk@2` に統一しています（`infra/README.md`）。

- `stacks/infra_stack.py`: API Gateway・6 つの Lambda・IAM・EventBridge
- `tests/`: CDK のテスト。Lambda が 2 つだったころの内容のままで失敗するため、CI では実行せず `cdk synth` で確認しています

CDK のパラメータの既定値は `OpenAIModel=gpt-4o-mini`・`DetectionMode=auto` で、そのままデプロイすると旧方式（`llm_score`）になります。

### `lambda/`
アプリケーションコード（Bot 本体）。

#### `app_inspect/` - 投稿検査
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambda エントリーポイント（署名検証・スタッフ除外・ローカルルール取得） |
| `services/inspection_flow.py` | 新規投稿・編集の処理の流れ |
| `services/moderation.py` | 判定の呼び出しと確信度 → severity の変換 |
| `services/violation_detector.py` | 違反判定（判定方式の本体） |
| `services/violation_transition.py` | 編集時の状態遷移 |
| `services/models.py` | 判定結果・イベントのデータ型 |
| `services/config.py` | 環境変数・シークレットの読み込み |
| `services/data/prompts/` | 判定プロンプト |
| `components/slack_event_parser.py` | イベント解析 |
| `components/slack_ui.py` | 通知メッセージ（Block Kit）の構築 |
| `components/slack_builder.py` | メッセージ・ボタン構築の後方互換用の再エクスポート |
| `components/slack_notifier.py` | 運営用チャンネルへの通知・編集時のスレッド返信 |
| `components/slack_identity.py` | 投稿者の情報の取得 |

#### `app_alert/` - 警告通知
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambda エントリーポイント |
| `services/actions.py` | ボタンの処理（承認・対応不要・再警告・対応終了） |

#### `app_remind/` - リマインド
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambda エントリーポイント |
| `services/reminder.py` | リマインド・期限超過の判定 |

#### `app_batch/` - 一括スキャン
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambda エントリーポイント（`dry_run` 対応） |
| `services/scanner.py` | チャンネルの過去投稿の取得 |

#### `app_oauth/` - OAuth 認証
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambda エントリーポイント |

#### `app_admin/` - 許可リスト管理
| ファイル | 説明 |
|----------|------|
| `handler.py` | Lambda エントリーポイント（許可リストへの `team_id` の追加） |

#### `common/` - 共通モジュール
| ファイル | 説明 |
|----------|------|
| `data/articles.json` | 規約の禁止事項 31 条文 |
| `notion_client.py` | Notion API クライアント |
| `slack_utils.py` | Slack ユーティリティ |
| `template_manager.py` | 警告文テンプレートの管理 |
| `secret_manager.py` | SSM パラメータストアからのシークレットの取得 |
| `observability.py` | 構造化ログ・メトリクス |
| `health.py` | ヘルスチェック（Notion への実行状況の記録） |

### `tests/`
テストコード。

| ディレクトリ | 説明 |
|-------------|------|
| `conftest.py` | pytest の設定・フィクスチャ（環境変数・外部サービスのモック） |
| `unit/` | ユニットテスト |
| `integration/` | 連携テスト・契約検証 |
| `repro/` | 既知の課題（`docs/requirements/issues.md`）の現在の動きを固定するテスト。課題を直したら期待値を書き換える |

---

## 開発の手順

### 開発環境（uv）
手元の開発には [uv](https://docs.astral.sh/uv/) のプロジェクト機能を使います。リポジトリ直下の `.venv` の依存は `pyproject.toml` と `uv.lock` が正で、Python の版は `.python-version`（3.12）で固定しています。`uv sync` で、Lambda の実行時の依存と `dev`（pytest など）・`eval`（pyyaml）のグループが入ります。`lambda/Dockerfile` と CI は pip で `requirements*.txt` を入れるため（`uv.lock` は読まない）、`requirements*.txt` も残しています。

| 仮想環境 | Python | 入れるもの | 用途 |
|---|---|---|---|
| `.venv/`（リポジトリ直下） | 3.12（Lambda の実行環境と同じ） | `uv sync`（`pyproject.toml`・`uv.lock`） | pytest・評価（promptfoo）・手元のスクリプト |
| `infra/.venv/` | 3.12 | `infra/requirements.txt`（uv のプロジェクトには含めない） | CDK |

```bash
# 前提（macOS）: brew install uv node
uv sync                       # .venv を uv.lock のとおりに作る・揃える
bash scripts/check_env.sh     # 任意: ツール・.venv と uv.lock の一致・テスト・AWS／Bedrock を確かめる
```
`pip install` は直接使わず、`uv sync` と `uv run` を使います（`uv run` は実行の前に `.venv` を `uv.lock` に揃える）。直下の `.venv` に `uv pip install` で入れたものは、次の `uv sync` で消えます。

依存を足すときは、次の 3 か所を同じ版で揃えます。

- `pyproject.toml`・`uv.lock`: `uv add <パッケージ>==<版>`（テストだけで使うものは `uv add --group dev <パッケージ>==<版>`）
- `requirements.txt`（CI の pytest 用）: 間接的な依存まで固定した一覧なので、新しく増えた間接的な依存も書き、`pyproject.toml` の `constraint-dependencies` にも足す
- `lambda/requirements.txt`（Lambda のイメージ用）: Lambda の実行時に使うものだけ

`uv lock --check` で、`uv.lock` が `pyproject.toml` と合っているかを確かめられます。

### テスト
```bash
uv run pytest tests/

# CI と同じ Python 3.13・同じ依存（uv.lock ではなく requirements.txt）で確かめる（使い捨ての環境）
uv run --no-project --isolated --python 3.13 --with-requirements requirements.txt pytest tests/ -q
```
CI（`.github/workflows/test_lambda.yml`）は Python 3.13 で `requirements.txt` を pip で入れ、`pytest tests/` を実行します。

### 判定の評価
```bash
cd evals && npm install
cd promptfoo
export PROMPTFOO_PYTHON="$(cd ../.. && pwd)/.venv/bin/python"
export PROMPTFOO_DISABLE_TELEMETRY=1
uv run python load_dataset.py <データセットのパス>/eval_posts.jsonl
npx promptfoo eval --no-cache -o output/results.json
uv run python summarize.py output/results.json
```
promptfoo は `PROMPTFOO_PYTHON` の Python で判定のコードを動かすので、リポジトリ直下の `.venv` を指定します。API キーの扱いと指標は `evals/README.md` を参照してください。

### インフラ
```bash
cd infra
uv venv --python 3.12 .venv
uv pip install -r requirements.txt
source .venv/bin/activate     # cdk.json は `python app.py` を実行するため、この環境を有効にしておく
npx aws-cdk@2 synth
deactivate
```
本番へのデプロイは手動のワークフロー（`.github/workflows/deploy.yml`）で行います。

### プロンプトの更新
- 本番: `lambda/app_inspect/services/data/prompts/`（`judge_violation.txt` は旧方式 `llm_score` 専用）
- 評価: `evals/promptfoo/`（作業ツリーのプロンプトがそのまま評価される）

### テストの追加
- ユニット: `tests/unit/test_<app>.py`
- 統合: `tests/integration/`
- 契約: `tests/integration/test_a_to_b_flow_contract.py`
- 既知の課題の再現: `tests/repro/test_issXX_*.py`

### ログ確認
- `lambda/common/observability.py` で構造化ログ
- CloudWatch Logs で参照