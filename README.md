# AWS Cost Notifier (Chatwork)

AWS Cost Explorer から「前日分の利用コスト」を取得し、Chatwork に通知する Lambda + EventBridge のサンプルです。  
通知内容は「合計」と「サービス別内訳」です。

本リポジトリは納品物ではなく、GitHub で再現できる成果物（IaC / 運用手順 / セキュリティ方針を含む）として整備しています。

---

## できること

- 毎日 9:00（JST）に自動実行
- 前日分のコストを取得して Chatwork に投稿
  - 合計
  - サービス別内訳
- Secrets は SSM Parameter Store（SecureString）で管理
- CloudFormation でリソース作成

---

## 想定アーキテクチャ

- EventBridge（スケジュール）  
  → Lambda（Cost Explorer 集計、Chatwork 投稿）  
  → Chatwork

構成図は `docs/architecture.md` を参照してください。

---

## 前提条件

- デプロイ先アカウントで Cost Explorer が利用可能であること
- AWS Organizations 配下のコストも含めたい場合は、原則として「管理/支払アカウント（Payer）」側で実行すること
- Chatwork 側で API トークンを発行できること（通知先ルームIDがわかること）

---

## 通知内容の仕様

- 対象期間：前日 00:00〜23:59（JST）相当の「1日分」
  - Cost Explorer は日次の集計単位で取得します
- 出力：
  - 合計金額
  - サービス別（上位 N 件などは実装で調整可能）

注意：Cost Explorer は請求データの反映が遅れる場合があります。前日分が完全に確定していないことがあります。

---

## JPY 表示について

Cost Explorer の返却通貨はアカウント設定や取得方法により異なります（USD になることが多いです）。  
本プロジェクトでは「Chatworkに JPY で送る」ために、以下いずれかの方針を選べるようにします。

- 固定レート運用（推奨：シンプル）
  - SSM に `USD/JPY` レートを保持し、USD を JPY に換算して通知
- 外部為替APIで自動取得（任意）
  - 外部依存が増えるが、より正確な金額を通知

本 README は固定レート運用を基本想定にしています。

---

## SSM Parameter Store 設計

以下のパラメータを作成してください。

### SecureString（秘密情報）

- `/cost-notifier/chatwork/token`
  - Chatwork API Token

### String（秘密でない）

- `/cost-notifier/chatwork/room_id`
  - 送信先ルームID
- `/cost-notifier/settings/currency`
  - `JPY`
- `/cost-notifier/settings/timezone`
  - `Asia/Tokyo`
- `/cost-notifier/settings/usd_jpy_rate`
  - 例：`150.0`（固定レート運用する場合）

値の例は `parameters/example-env.md` を参照してください。

---

## デプロイ手順（CloudFormation）

大きく以下の流れです。

1. Lambda のコードを zip 化する
2. zip を S3 にアップロードする
3. CloudFormation でデプロイする（S3 の zip を参照）

`scripts/package.sh` と `scripts/deploy.sh` を用意する想定です。

### 1) zip 作成と S3 アップロード

例（後述のスクリプトで自動化予定）：

- `src/` を zip 化
- `s3://<bucket>/<key>` にアップロード

### 2) CloudFormation デプロイ

例：

```bash
aws cloudformation deploy \
  --stack-name cost-notifier-chatwork \
  --template-file template.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --parameter-overrides \
    ProjectName=cost-notifier \
    CodeS3Bucket=<your-bucket> \
    CodeS3Key=<your-key> \
    SsmChatworkTokenPath=/cost-notifier/chatwork/token \
    SsmChatworkRoomIdPath=/cost-notifier/chatwork/room_id \
    ScheduleExpression="cron(0 0 * * ? *)"
