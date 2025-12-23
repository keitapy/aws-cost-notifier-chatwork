#!/usr/bin/env bash
set -euo pipefail

# ============================================================
# Lambda packaging script
#
# 目的:
# - Lambdaに必要なファイル（app.py, parameters.json 等）をzipにまとめる
# - （必要なら）requirements.txt の依存ライブラリを同梱する
# - 作ったzipをS3にアップロードして、CloudFormationから参照できるようにする
# ============================================================

# ---- デフォルト ----
SRC_DIR="src"
OUT_DIR="dist"
ZIP_NAME="lambda.zip"   # 生成されるzip名（OUT_DIR配下）
S3_BUCKET=""
S3_KEY=""

AWS_PROFILE=""
AWS_REGION=""

# requirements を同梱するか（auto: requirements.txt があれば同梱、なければスキップ）
INSTALL_DEPS_MODE="auto"  # auto|on|off

usage() {
  cat <<'EOF'
Usage:
  ./scripts/package.sh \
    --bucket <s3-bucket> \
    --key <s3-key> \
    [--zip-name <name>] \
    [--src <src-dir>] \
    [--out <out-dir>] \
    [--deps <auto|on|off>] \
    [--profile <aws-profile>] \
    [--region <aws-region>]

Examples:
  ./scripts/package.sh --bucket my-artifact-bucket --key lambda/cost-notifier.zip

  # zip名を変えたい場合
  ./scripts/package.sh --bucket my-artifact-bucket --key lambda/cost-notifier.zip --zip-name cost-notifier.zip

Notes:
- このスクリプトは zip を作って S3 にアップロードします。
- CloudFormationの CodeS3Bucket/CodeS3Key にこの値を渡してください。
EOF
}

# ---- 引数パース ----
while [[ $# -gt 0 ]]; do
  case "$1" in
    --bucket) S3_BUCKET="$2"; shift 2 ;;
    --key) S3_KEY="$2"; shift 2 ;;
    --zip-name) ZIP_NAME="$2"; shift 2 ;;
    --src) SRC_DIR="$2"; shift 2 ;;
    --out) OUT_DIR="$2"; shift 2 ;;
    --deps) INSTALL_DEPS_MODE="$2"; shift 2 ;;
    --profile) AWS_PROFILE="$2"; shift 2 ;;
    --region) AWS_REGION="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown option: $1"; usage; exit 1 ;;
  esac
done

# ---- 必須チェック ----
if [[ -z "${S3_BUCKET}" ]]; then
  echo "ERROR: --bucket is required"
  usage
  exit 1
fi
if [[ -z "${S3_KEY}" ]]; then
  echo "ERROR: --key is required"
  usage
  exit 1
fi
if [[ ! -d "${SRC_DIR}" ]]; then
  echo "ERROR: source dir not found: ${SRC_DIR}"
  exit 1
fi
if [[ ! -f "${SRC_DIR}/app.py" ]]; then
  echo "ERROR: ${SRC_DIR}/app.py not found"
  exit 1
fi
if [[ ! -f "${SRC_DIR}/parameters.json" ]]; then
  echo "ERROR: ${SRC_DIR}/parameters.json not found (message templates are managed here)"
  exit 1
fi

# ---- AWS CLI オプション ----
AWS_OPTS=()
if [[ -n "${AWS_PROFILE}" ]]; then
  AWS_OPTS+=(--profile "${AWS_PROFILE}")
fi
if [[ -n "${AWS_REGION}" ]]; then
  AWS_OPTS+=(--region "${AWS_REGION}")
fi

# ---- 出力先準備 ----
mkdir -p "${OUT_DIR}"
WORK_DIR="$(mktemp -d)"
cleanup() {
  rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

echo "Packaging Lambda..."
echo "  SRC_DIR:   ${SRC_DIR}"
echo "  OUT_DIR:   ${OUT_DIR}"
echo "  ZIP_NAME:  ${ZIP_NAME}"
echo "  S3:        s3://${S3_BUCKET}/${S3_KEY}"
echo "  DEPS:      ${INSTALL_DEPS_MODE}"
echo

# ---- ワークディレクトリに必要ファイルをコピー ----
# ここに「Lambdaに入れたいもの」を集める
cp "${SRC_DIR}/app.py" "${WORK_DIR}/app.py"
cp "${SRC_DIR}/parameters.json" "${WORK_DIR}/parameters.json"

# requirements.txt があれば一緒にコピー（zipに入れる必要はないが、同梱判断に使う）
REQ_FILE="${SRC_DIR}/requirements.txt"
HAS_REQ="false"
if [[ -f "${REQ_FILE}" ]]; then
  HAS_REQ="true"
fi

# ---- 依存ライブラリ同梱（必要な場合のみ）----
# boto3 はLambdaに基本入っているので、本プロジェクトは依存無しでも動く想定。
# requests等を入れたい場合に備えて処理を用意してある。
if [[ "${INSTALL_DEPS_MODE}" == "on" || ( "${INSTALL_DEPS_MODE}" == "auto" && "${HAS_REQ}" == "true" ) ]]; then
  if [[ "${HAS_REQ}" == "false" ]]; then
    echo "WARN: --deps is on/auto but requirements.txt not found. Skip deps install."
  else
    echo "Installing dependencies from ${REQ_FILE} ..."
    # Lambdaのzip直下にライブラリを入れるため、targetはWORK_DIRにする
    python3 -m pip install -r "${REQ_FILE}" -t "${WORK_DIR}" --no-user
  fi
else
  echo "Skip dependency install."
fi

# ---- zip作成 ----
ZIP_PATH="${OUT_DIR}/${ZIP_NAME}"
rm -f "${ZIP_PATH}"

(
  cd "${WORK_DIR}"
  # zip コマンドが必要です（mac / linux なら通常入ってます）
  zip -qr "${OLDPWD}/${ZIP_PATH}" .
)

echo "Created zip: ${ZIP_PATH}"

# ---- S3アップロード ----
echo "Uploading to S3..."
aws "${AWS_OPTS[@]}" s3 cp "${ZIP_PATH}" "s3://${S3_BUCKET}/${S3_KEY}"

echo
echo "Done."
echo "Next: Deploy CloudFormation with:"
echo "  CodeS3Bucket=${S3_BUCKET}"
echo "  CodeS3Key=${S3_KEY}"
