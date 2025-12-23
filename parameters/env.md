# SSM Parameter Store 設定（env.md）

このプロジェクトは、Chatwork のトークンや通知先ルームIDなどを **AWS Systems Manager Parameter Store（SSM）** に保存し、Lambda 実行時に参照します。

このファイルは「どのパラメータを、どの名前で作るか」と「作成手順」をまとめたものです。  
値（トークン等）を Git に置かないため、ここではサンプル形式と登録コマンドのみを記載します。

---

## なぜSSMに置くのか

- GitHubに秘密情報（Chatwork Token等）を置かないため
- CloudFormationテンプレートを汎用化しやすい（SSMのパスだけ渡す）
- ローテーションや差し替えがしやすい（SSMの値更新だけで対応できる）

---

## 使うパラメータ一覧（推奨）

### 1) Chatwork API トークン（必須）
- Name: `/cost-notifier/chatwork/token`
- Type: `SecureString`
- Value: `xxxxxxxxxxxxxxxxxxxx`（Chatwork API Token）
- 説明: Chatwork API の認証に使います。必ず SecureString にしてください。

### 2) Chatwork 送信先ルームID（必須）
- Name: `/cost-notifier/chatwork/room_id`
- Type: `String`
- Value: `123456789`
- 説明: 通知を投稿するルームID。

### 3) USD/JPY レート（推奨）
- Name: `/cost-notifier/settings/usd_jpy_rate`
- Type: `String`
- Value: `150.0`
- 説明: Cost Explorer が USD を返す場合に、JPY表示に換算するための固定レートです。

### 4) 表示設定（任意）
※このプロジェクトでは基本的に CloudFormation の環境変数で渡しますが、SSMに寄せたい場合の例です。

- Name: `/cost-notifier/settings/currency`
- Type: `String`
- Value: `JPY`

- Name: `/cost-notifier/settings/timezone`
- Type: `String`
- Value: `Asia/Tokyo`

---

## 登録手順（AWS CLI）

前提: デプロイ先アカウント/リージョンに対して AWS CLI が実行できること。

### Chatwork Token（SecureString）
```bash
aws ssm put-parameter \
  --name "/cost-notifier/chatwork/token" \
  --type "SecureString" \
  --value "YOUR_CHATWORK_API_TOKEN" \
  --overwrite
