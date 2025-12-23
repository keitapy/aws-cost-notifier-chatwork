#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# CloudFormation deploy script
#
# 目的:
# - aws cloudformation deploy を毎回手打ちせずに済むようにする
# - 必須パラメータの指定漏れ/タイプミスを防ぐ
# - 将来 dev/stg/prod など環境を切り替えやすくする
# ============================================================

# ---- このリポジトリの前提ファイル ----
TEMPLATE_FILE="template.yml"

# ---- 使い方表示 ----
usage() {
  cat <<'EOF'
Usage:
  ./scripts/deploy.sh \
    --stack-name <stack-name> \
    --code-bucket <s3-bucket> \
    --code-key <s3-key> \
    [--project-name <name>] \
    [--schedule "cron(0 0 * * ? *)"] \
    [--cost-metric <UnblendedCost|AmortizedCost|...>] \
    [--top-services <number>] \
    [--log-retention <days>] \
    [--timezone <tz>] \
    [--currency <JPY|USD>] \
    [--token-path <ssm-path>] \
    [--room-path <ssm-path>] \
    [--rate-path <ssm-path>] \
    [--profile <aws-profile>] \
    [--region <aws-region>]

Examples:
  ./scripts/deploy.sh \
    --stack-name cost-notifier-chatwork \
    --code-bucket my-artifact-bucket \
    --code-key lambda/cost-notifier-chatwork.zip

Notes:
- 09:00 JST = 00:00 UTC なので、毎日9時JSTなら schedule は cron(0 0 * * ? *) が基本です。
EOF
}

# ---- 引数のデフォルト ----
STACK_NAME=""
PROJECT_NAME="cost-notifier"

CODE_BUCKET=""
CODE_KEY=""

# 毎日9:00(JST) = 毎日0:00(UTC)
SCHEDULE_EXPRESSION='cron(0 0 * * ? *)'

COST_METRIC="UnblendedCost"
TOP_SERVICES="15"
LOG_RETENTION="30"

TIMEZONE="Asia/Tokyo"
CURRENCY="JPY"

SSM_TOKEN_PATH="/cost-notifier/chatwork/token"
SSM_ROOM_PATH="/cost-notifier/chatwork/room_id"
SSM_RATE_PATH="/cost-notifier/settings/usd_jpy_rate"

AWS_PROFILE=""
AWS_REGION=""

# ---- 引数パース ----
while [[ $# -gt 0 ]]; do
  case "$1" in
    --stack-name) STACK_NAME="$2"; shift 2 ;;
    --project-name) PROJECT_NAME="$2"; shift 2 ;;

    --code-bucket) CODE_BUCKET="$2"; shift 2 ;;
    --code-key) CODE_KEY="$2"; shift 2 ;;

    --schedule) SCHEDULE_EXPRESSION="$2"; shift 2 ;;
    --cost-metric) COST_METRIC="$2"; shift 2 ;;
    --top-services) TOP_SERVICES="$2"; shift 2 ;;
    --log-retention) LOG_RETENTION="$2"; shift 2 ;;
    --timezone) TIMEZONE="$2"; shift 2 ;;
    --currency) CURRENCY="$2"; shift 2 ;;

    --token-path) SSM_TOKEN_PATH="$2"; shift 2 ;;
    --room-path) SSM_ROOM_PATH="$2"; shift 2 ;;
    --rate-path) SSM_RATE_PATH="$2"; shift 2 ;;

    --profile) AWS_PROFILE="$2"; shift 2 ;;
    --region) AWS_REGION="$2"; shift 2 ;;

    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1"; usage; exit 1 ;;
  esac
done

# ---- 必須チェック ----
if [[ -z "${STACK_NAME}" ]]; then
  echo "ERROR: --stack-name is required"
  usage
  exit 1
fi

if [[ -z "${CODE_BUCKET}" ]]; then
  echo "ERROR: --code-bucket is required"
  usage
  exit 1
fi

if [[ -z "${CODE_KEY}" ]]; then
  echo "ERROR: --code-key is required"
  usage
  exit 1
fi

if [[ ! -f "${TEMPLATE_FILE}" ]]; then
  echo "ERROR: template file not found: ${TEMPLATE_FILE}"
  exit 1
fi

# ---- AWS CLI オプション組み立て（profile/regionは任意）----
AWS_OPTS=()
if [[ -n "${AWS_PROFILE}" ]]; then
  AWS_OPTS+=(--profile "${AWS_PROFILE}")
fi
if [[ -n "${AWS_REGION}" ]]; then
  AWS_OPTS+=(--region "${AWS_REGION}")
fi

echo "Deploying stack..."
echo "  StackName:         ${STACK_NAME}"
echo "  Template:          ${TEMPLATE_FILE}"
echo "  ProjectName:       ${PROJECT_NAME}"
echo "  CodeS3Bucket:      ${CODE_BUCKET}"
echo "  CodeS3Key:         ${CODE_KEY}"
echo "  Schedule:          ${SCHEDULE_EXPRESSION}"
echo "  CostMetric:        ${COST_METRIC}"
echo "  TopServices:       ${TOP_SERVICES}"
echo "  LogRetentionDays:  ${LOG_RETENTION}"
echo "  Timezone:          ${TIMEZONE}"
echo "  Currency:          ${CURRENCY}"
echo "  SSM Token Path:    ${SSM_TOKEN_PATH}"
echo "  SSM Room  Path:    ${SSM_ROOM_PATH}"
echo "  SSM Rate  Path:    ${SSM_RATE_PATH}"
echo

# ---- デプロイ本体 ----
aws "${AWS_OPTS[@]}" cloudformation deploy \
  --stack-name "${STACK_NAME}" \
  --template-file "${TEMPLATE_FILE}" \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    ProjectName="${PROJECT_NAME}" \
    CodeS3Bucket="${CODE_BUCKET}" \
    CodeS3Key="${CODE_KEY}" \
    ScheduleExpression="${SCHEDULE_EXPRESSION}" \
    CostMetric="${COST_METRIC}" \
    TopServices="${TOP_SERVICES}" \
    LogRetentionDays="${LOG_RETENTION}" \
    Timezone="${TIMEZONE}" \
    Currency="${CURRENCY}" \
    SsmChatworkTokenPath="${SSM_TOKEN_PATH}" \
    SsmChatworkRoomIdPath="${SSM_ROOM_PATH}" \
    SsmUsdJpyRatePath="${SSM_RATE_PATH}"

echo
echo "Deploy finished."
echo "Tip: Check CloudFormation Events and Lambda CloudWatch Logs if something fails."
