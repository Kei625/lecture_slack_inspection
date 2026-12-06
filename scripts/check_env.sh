#!/usr/bin/env bash
# PJT04 開発環境の確認スクリプト（macOS + uv）
#
# 使い方（リポジトリ直下で）:
#   bash scripts/check_env.sh              # すべて確認（Bedrock を 1 回だけ呼ぶ。費用はごくわずか）
#   bash scripts/check_env.sh --skip-aws   # AWS / Bedrock の確認を省く
#   bash scripts/check_env.sh --skip-tests # pytest を省く
#
# 秘密情報（キー・アカウント ID の全桁）は表示しない。結果はチーム内ならそのまま貼り付けて共有してよい
# （ホームのパスと GitHub のユーザー名は表示されるので、公開の場に貼るときは伏せる）。

set -u

SKIP_AWS=0
SKIP_TESTS=0
for arg in "$@"; do
  case "$arg" in
    --skip-aws) SKIP_AWS=1 ;;
    --skip-tests) SKIP_TESTS=1 ;;
    *) echo "不明なオプション: $arg"; exit 2 ;;
  esac
done

PASS=0
WARN=0
FAIL=0
pass() { printf '  [PASS] %s\n' "$1"; PASS=$((PASS + 1)); }
warn() { printf '  [WARN] %s\n' "$1"; WARN=$((WARN + 1)); }
fail() { printf '  [FAIL] %s\n' "$1"; FAIL=$((FAIL + 1)); }
section() { printf '\n== %s ==\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }

# major.minor を整数で比べる（$1 >= $2 なら 0）
ver_ge() {
  local a_major a_minor b_major b_minor
  a_major=$(printf '%s' "$1" | cut -d. -f1); a_minor=$(printf '%s' "$1" | cut -d. -f2)
  b_major=$(printf '%s' "$2" | cut -d. -f1); b_minor=$(printf '%s' "$2" | cut -d. -f2)
  a_minor=${a_minor:-0}; b_minor=${b_minor:-0}
  [ "$a_major" -gt "$b_major" ] && return 0
  [ "$a_major" -eq "$b_major" ] && [ "$a_minor" -ge "$b_minor" ] && return 0
  return 1
}

REPO=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
cd "$REPO" || exit 1
VENV_PY="$REPO/.venv/bin/python"

# ---------------------------------------------------------------------------
section "1. マシンと OS"
printf '  OS: %s %s / arch: %s\n' "$(uname -s)" "$( (sw_vers -productVersion 2>/dev/null) || uname -r)" "$(uname -m)"
if [ "$(uname -m)" = "arm64" ]; then
  warn "Apple Silicon（arm64）。CDK の Lambda はアーキテクチャ未指定（x86_64）なので、deploy の前にイメージの platform か Lambda の architecture を揃える"
else
  pass "x86_64"
fi

# ---------------------------------------------------------------------------
section "2. コマンドラインツール"
for t in git uv node npm aws; do
  pkg=$t; [ "$t" = "aws" ] && pkg=awscli; [ "$t" = "npm" ] && pkg=node
  if have "$t"; then pass "$t: $("$t" --version 2>&1 | head -1)"; else fail "$t が見つからない（brew install $pkg）"; fi
done
for t in gh direnv; do
  if have "$t"; then pass "$t: $("$t" --version 2>&1 | head -1)"; else warn "$t が無い（任意。brew install $t）"; fi
done
# Docker は CDK の deploy で Lambda のイメージを作るときに要る（synth と pytest・評価には要らない）
if have docker; then
  if docker info >/dev/null 2>&1; then
    pass "docker: $(docker --version 2>&1 | head -1)（デーモン起動中）"
  else
    warn "docker はあるがデーモンが動いていない（deploy の前に Docker Desktop などを起動する）"
  fi
else
  warn "docker が無い（deploy をするときだけ要る）"
fi
if have node; then
  NODE_VER=$(node -v | sed 's/^v//')
  if ver_ge "$NODE_VER" "20.0"; then pass "Node.js $NODE_VER（20 以上）"; else fail "Node.js $NODE_VER は古い（20 以上にする）"; fi
fi
if have aws; then
  case "$(aws --version 2>&1)" in
    aws-cli/2*) pass "AWS CLI v2" ;;
    *) fail "AWS CLI v2 ではない（brew install awscli）" ;;
  esac
fi

# ---------------------------------------------------------------------------
section "3. リポジトリ"
if [ -f CLAUDE.md ] && [ -d lambda/app_inspect ] && [ -d evals/promptfoo ]; then
  pass "リポジトリ直下: $REPO"
else
  fail "lecture_slack_inspection の直下で実行していない（今: $REPO）"
fi
ORIGIN=$(git remote get-url origin 2>/dev/null || true)
UPSTREAM=$(git remote get-url upstream 2>/dev/null || true)
case "$ORIGIN" in
  *matsuolab/lecture_slack_inspection*) fail "origin が matsuolab 本体を指している（自分のフォークにする）: $ORIGIN" ;;
  *lecture_slack_inspection*) pass "origin = 自分のフォーク: $ORIGIN" ;;
  "") fail "origin が無い" ;;
  *) warn "origin が想定外: $ORIGIN" ;;
esac
case "$UPSTREAM" in
  *matsuolab/lecture_slack_inspection*) pass "upstream = matsuolab 本体" ;;
  "") warn "upstream が無い（git remote add upstream https://github.com/matsuolab/lecture_slack_inspection.git）" ;;
  *) warn "upstream が想定外: $UPSTREAM" ;;
esac
BRANCH=$(git branch --show-current 2>/dev/null || true)
if [ "$BRANCH" = "main" ]; then warn "main ブランチで作業している（作業用ブランチを切るとよい）"; else pass "ブランチ: $BRANCH"; fi

# ---------------------------------------------------------------------------
section "4. Python 仮想環境（.venv）"
if [ -x "$VENV_PY" ]; then
  PY_VER=$("$VENV_PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')
  case "$PY_VER" in
    3.12.*) pass ".venv の Python $PY_VER（Lambda と同じ 3.12）" ;;
    3.13.*) warn ".venv の Python $PY_VER（CI と同じだが、本番の Lambda は 3.12）" ;;
    *) fail ".venv の Python $PY_VER（3.12 で作り直す: uv venv --python 3.12 .venv）" ;;
  esac
  if grep -q '^uv = ' "$REPO/.venv/pyvenv.cfg" 2>/dev/null; then
    pass ".venv は uv で作られている（$(grep '^uv = ' "$REPO/.venv/pyvenv.cfg")）"
  else
    warn ".venv は uv で作られていない（python -m venv など）。uv venv --python 3.12 .venv で作り直すとよい"
  fi
else
  fail ".venv が無い（uv venv --python 3.12 .venv）"
fi

CUR_PY=$(command -v python 2>/dev/null || true)
if [ "$CUR_PY" = "$REPO/.venv/bin/python" ]; then
  pass "今のシェルの python は .venv のもの"
else
  warn "今のシェルの python が .venv ではない（${CUR_PY:-なし}）。source .venv/bin/activate か direnv allow"
fi

if [ -f .python-version ]; then
  case "$(tr -d '[:space:]' < .python-version)" in
    3.12*) pass ".python-version = $(tr -d '[:space:]' < .python-version)" ;;
    *) warn ".python-version が 3.12 ではない（$(tr -d '[:space:]' < .python-version)）。Lambda は 3.12" ;;
  esac
elif [ -f python-version ]; then
  warn "python-version の先頭にドットが無く、uv に読まれない（git mv python-version .python-version）"
else
  warn ".python-version が無い（uv python pin 3.12）"
fi

if [ -x "$VENV_PY" ]; then
  # 依存の正は pyproject.toml と uv.lock。環境が uv.lock と一致しているかを uv に判定させる
  # （プラットフォーム条件付きの依存、例えば Windows だけの colorama も正しく扱われる）
  # （uv sync --locked --check は lock のずれを見落とすので、lock と環境を分けて確かめる）
  if [ -f uv.lock ]; then
    if uv lock --check >/dev/null 2>&1; then
      pass "uv.lock が pyproject.toml と合っている"
    else
      fail "uv.lock が pyproject.toml と合っていない（uv lock で更新してコミット）"
    fi
    SYNC_OUT=$(uv sync --frozen --check 2>&1)
    if [ $? -eq 0 ]; then
      pass ".venv が uv.lock と一致している（dev・eval グループを含む）"
    else
      fail ".venv が uv.lock と一致していない → uv sync（差分: $(printf '%s' "$SYNC_OUT" | grep -E '^ [-+~] ' | head -5 | tr '\n' ' ')）"
    fi
  else
    fail "uv.lock が無い（uv lock）"
  fi

  if "$VENV_PY" -c 'import sys; sys.path.insert(0, "lambda"); import app_inspect.services.violation_detector' 2>/dev/null; then
    pass "lambda のコードを import できる（violation_detector）"
  else
    fail "violation_detector を import できない"
  fi
fi

# ---------------------------------------------------------------------------
section "5. 自動テスト（pytest）"
if [ "$SKIP_TESTS" -eq 1 ]; then
  warn "--skip-tests のため省略"
elif [ -x "$VENV_PY" ]; then
  TEST_OUT=$("$VENV_PY" -m pytest tests/ -q -p no:cacheprovider 2>&1 | tail -1)
  case "$TEST_OUT" in
    *failed*|*error*) fail "pytest: $TEST_OUT" ;;
    *passed*) pass "pytest: $TEST_OUT" ;;
    *) fail "pytest の結果を読めない: $TEST_OUT" ;;
  esac
  if [ -f tests/unit/test_bedrock_chat.py ]; then
    BR_OUT=$("$VENV_PY" -m pytest tests/unit/test_bedrock_chat.py -q -p no:cacheprovider 2>&1 | tail -1)
    case "$BR_OUT" in
      *failed*|*error*) fail "Bedrock アダプターのテスト: $BR_OUT" ;;
      *passed*) pass "Bedrock アダプターのテスト: $BR_OUT" ;;
      *) warn "Bedrock アダプターのテストの結果を読めない: $BR_OUT" ;;
    esac
  else
    warn "tests/unit/test_bedrock_chat.py がまだ無い（Phase 1 で追加）"
  fi
else
  fail ".venv が無いため pytest を実行できない"
fi

# ---------------------------------------------------------------------------
section "6. promptfoo"
if [ -d evals/node_modules/promptfoo ]; then
  PF_VER=$(cd evals && node -p "require('./node_modules/promptfoo/package.json').version" 2>/dev/null)
  WANT_PF=$(cd evals && node -p "require('./package.json').devDependencies.promptfoo" 2>/dev/null)
  if [ "$PF_VER" = "$WANT_PF" ]; then pass "promptfoo $PF_VER（package.json と一致）"; else warn "promptfoo $PF_VER（package.json は $WANT_PF）。cd evals && npm ci"; fi
else
  fail "promptfoo が入っていない（cd evals && npm install）"
fi

# ---------------------------------------------------------------------------
section "7. 環境変数"
for v in AWS_PROFILE AWS_REGION JUDGE_MODEL DETECTION_MODE LLM_PROVIDER PROMPTFOO_PYTHON; do
  val=$(eval "printf '%s' \"\${$v:-}\"")
  if [ -n "$val" ]; then pass "$v=$val"; else warn "$v が未設定（.envrc を direnv allow したか）"; fi
done
if [ "${PROMPTFOO_DISABLE_TELEMETRY:-}" = "1" ]; then pass "PROMPTFOO_DISABLE_TELEMETRY=1"; else warn "PROMPTFOO_DISABLE_TELEMETRY=1 が未設定"; fi
if [ -n "${PROMPTFOO_PYTHON:-}" ]; then
  if [ -x "$PROMPTFOO_PYTHON" ] && "$PROMPTFOO_PYTHON" -c 'import yaml, openai, boto3' 2>/dev/null; then
    pass "PROMPTFOO_PYTHON は実在し、yaml・openai・boto3 を import できる"
  else
    fail "PROMPTFOO_PYTHON（$PROMPTFOO_PYTHON）が無いか、依存が入っていない"
  fi
fi
case "${DETECTION_MODE:-}" in
  ""|luna|decisions|llm_score|auto) : ;;
  *) fail "DETECTION_MODE=${DETECTION_MODE} は ViolationDetector が受け付けない値" ;;
esac
for v in OPENAI_API_KEY AWS_SECRET_ACCESS_KEY; do
  val=$(eval "printf '%s' \"\${$v:-}\"")
  if [ -n "$val" ]; then warn "$v がシェルに入っている（値は表示しない）。開発用のキーか確認する"; fi
done

# ---------------------------------------------------------------------------
section "8. AWS と Bedrock"
if [ "$SKIP_AWS" -eq 1 ]; then
  warn "--skip-aws のため省略"
elif ! have aws; then
  fail "aws コマンドが無い"
else
  ACCOUNT=$(aws sts get-caller-identity --query Account --output text 2>/dev/null || true)
  if [ -n "$ACCOUNT" ] && [ "$ACCOUNT" != "None" ]; then
    pass "AWS の認証 OK（アカウント ****${ACCOUNT: -4}、プロファイル ${AWS_PROFILE:-default}）"
    if [ -n "${JUDGE_MODEL:-}" ]; then
      BR=$(aws bedrock-runtime converse \
        --region "${BEDROCK_REGION:-${AWS_REGION:-ap-northeast-1}}" \
        --model-id "$JUDGE_MODEL" \
        --messages '[{"role":"user","content":[{"text":"Reply with OK only."}]}]' \
        --inference-config '{"maxTokens":10,"temperature":0}' \
        --query 'output.message.content[0].text' --output text 2>&1)
      case "$BR" in
        *rror*|*xception*|*denied*|*Denied*) fail "Bedrock の呼び出しに失敗: $(printf '%s' "$BR" | head -2 | tr '\n' ' ')" ;;
        *) pass "Bedrock（$JUDGE_MODEL）が応答: $(printf '%s' "$BR" | head -1)" ;;
      esac
    else
      warn "JUDGE_MODEL が未設定のため Bedrock の呼び出しを省略"
    fi
    if [ -x "$VENV_PY" ] && [ -f lambda/common/bedrock_chat.py ] && [ -n "${JUDGE_MODEL:-}" ]; then
      AD=$("$VENV_PY" - <<'PY' 2>&1
import json, os, sys
sys.path.insert(0, "lambda")
from common.bedrock_chat import BedrockChatClient
resp = BedrockChatClient().chat.completions.create(
    model=os.environ["JUDGE_MODEL"],
    messages=[{"role": "user", "content": "Is 'Join our external LINE group!' a solicitation? Answer with the tool."}],
    response_format={"type": "json_schema", "json_schema": {"name": "check", "schema": {
        "type": "object",
        "properties": {"decision": {"type": "string", "enum": ["warn", "safe"]}},
        "required": ["decision"]}}},
    max_tokens=50,
)
print(json.loads(resp.choices[0].message.content).get("decision"), resp.usage.prompt_tokens, resp.usage.completion_tokens)
PY
)
      case "$AD" in
        warn*|safe*) pass "アダプター経由の構造化出力 OK（decision・入力・出力トークン: $AD）" ;;
        *) fail "アダプター経由の呼び出しに失敗: $(printf '%s' "$AD" | tail -1)" ;;
      esac
    fi
  else
    fail "AWS の認証に失敗（aws sso login --profile ${AWS_PROFILE:-<プロファイル>} など）"
  fi
fi

# ---------------------------------------------------------------------------
section "9. 評価データ"
TC=evals/promptfoo/datasets/testcases.yaml
if [ -f "$TC" ]; then
  N=$(grep -c '^- ' "$TC" 2>/dev/null || true)
  pass "testcases.yaml あり（約 $N 件）"
else
  warn "testcases.yaml が無い（データセットを受け取ったら load_dataset.py で変換）"
fi

# ---------------------------------------------------------------------------
section "10. Git の安全確認（コミットしてはいけないもの）"
for p in .venv evals/promptfoo/datasets/x evals/promptfoo/output/x .envrc .env evals/node_modules/x; do
  if git check-ignore -q "$p" 2>/dev/null; then pass "無視されている: $p"; else
    case "$p" in
      .envrc) warn "無視されていない: .envrc（秘密情報を書かないなら必須ではない）" ;;
      *) fail "無視されていない: $p（.gitignore を確認）" ;;
    esac
  fi
done
TRACKED_DS=$(git ls-files | grep -c '\.DS_Store$' || true)
if [ "$TRACKED_DS" -eq 0 ]; then pass ".DS_Store は追跡されていない"; else warn ".DS_Store が ${TRACKED_DS} 個追跡されている（git rm --cached）"; fi
SECRET_HITS=$(git grep -nIE 'sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|xox[abposr]-[0-9A-Za-z-]{10,}|secret_[A-Za-z0-9]{30,}|ntn_[A-Za-z0-9]{30,}' -- . ':!*.lock' ':!package-lock.json' 2>/dev/null | wc -l | tr -d ' ')
if [ "$SECRET_HITS" -eq 0 ]; then pass "追跡中のファイルにキーらしき文字列は無い"; else fail "キーらしき文字列が ${SECRET_HITS} か所（git grep で確認。値はここに表示しない）"; fi
STAGED_DATA=$(git diff --cached --name-only | grep -cE '(^|/)(datasets|output)/|eval_posts' || true)
if [ "$STAGED_DATA" -eq 0 ]; then pass "ステージにデータ・結果のファイルは無い"; else fail "ステージにデータ・結果のファイルがある（git restore --staged）"; fi
if [ -f LICENSE ]; then pass "LICENSE あり"; else warn "LICENSE が無い（提出までに Apache License 2.0 を追加）"; fi

# ---------------------------------------------------------------------------
section "結果"
printf '  PASS %d / WARN %d / FAIL %d\n' "$PASS" "$WARN" "$FAIL"
if [ "$FAIL" -eq 0 ]; then
  echo "  → 開発を始められる状態です（WARN は内容を見て判断）"
  exit 0
else
  echo "  → FAIL の行を上から順に直してください"
  exit 1
fi
