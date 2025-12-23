# Security

このドキュメントは、AWS Cost Notifier (Chatwork) のセキュリティ設計・運用上の注意点をまとめたものです。  
本プロジェクトは「コスト情報（請求関連）」と「外部通知（Chatwork API）」を扱うため、**秘密情報の保護**と**最小権限**を重視します。

---

## セキュリティの基本方針

- 秘密情報（Chatwork Token 等）を GitHub に置かない
- Lambda 実行ロールは最小権限を基本とする
- 設定値の責務を分離する（コード・テンプレ・SSM）
- 誤送信/誤設定に備え、ログと運用手順を残す

---

## 秘密情報の扱い

### 何が秘密情報か
- Chatwork API Token（認証情報）
- （運用次第）Chatwork Room ID も内部情報として扱う
- その他、将来追加されるWebhook URLやAPIキー類

### どこに保存するか
- Chatwork Token は **SSM Parameter Store の SecureString** に保存します
- GitHub リポジトリには保存しません

SSM例:
- `/cost-notifier/chatwork/token`（SecureString）
- `/cost-notifier/chatwork/room_id`（String）

### なぜ SecureString か
- SSM が KMS で暗号化し、参照時に復号します
- 誤って平文が露出しにくく、監査上も説明しやすいです

---

## KMS（復号）について

SecureString を使う場合、Lambda は内部的に KMS 復号が必要になります。  
そのため IAM ロールに `kms:Decrypt` を付与します。

推奨:
- `kms:Decrypt` に `kms:ViaService` 条件を付けて「SSM経由」に限定する  
  （テンプレでもこの制約を付与しています）

---

## IAM（最小権限）の考え方

Lambda 実行ロールが必要とする権限は以下です。

### Cost Explorer
- `ce:GetCostAndUsage`
  - コスト取得のために必要
  - Cost Explorer はリソース単位での絞り込みが難しく、`Resource: "*"` になることが多い点に注意

### SSM Parameter Store
- `ssm:GetParameter`
- `ssm:GetParameters`
  - Token/RoomID/Rate の取得に必要

可能ならより厳密にする:
- 参照する SSM パラメータの ARN を限定する
- 使用するパスにプレフィックスを設け、範囲を絞る（例：`/cost-notifier/*`）

### CloudWatch Logs
- `logs:CreateLogGroup`
- `logs:CreateLogStream`
- `logs:PutLogEvents`
  - 実行ログ出力に必要

### KMS
- `kms:Decrypt`
  - SecureString の復号に必要
  - `kms:ViaService` 条件で `ssm.<region>.amazonaws.com` のみに制限する

---

## ネットワーク設計（VPCに入れない理由）

本プロジェクトの Lambda は外部サービス（Chatwork API）へ HTTPS で通信します。  
Lambda を VPC に入れると、NAT Gateway 等が必要になり、**コストと運用が増加**します。

原則:
- VPC に入れずに実行（デフォルトの Lambda ネットワーク）

VPC に入れるケース:
- 組織ポリシーで Lambda を VPC 内に限定している
- PrivateLink 経由の通信など、ネットワーク制約がある

その場合の注意:
- Chatwork への到達性（NAT/Firewall）を確保する
- タイムアウト/リトライの設計を見直す

---

## ログの取り扱い

- CloudWatch Logs に **秘密情報を出力しない**
  - Token や SSM の値そのものをログに出さない
- 例外的にデバッグが必要な場合でも、マスキングして出す

推奨:
- ログ保持期間を CloudFormation で設定し、無期限にならないようにする（テンプレで対応済み）

---

## Chatwork 送信の安全性

- 誤ったルームIDに送ると、情報漏えい（誤送信）になります
- ルームIDはSSM管理とし、環境ごとに分離するのが安全です
  - 例：`/dev/cost-notifier/chatwork/room_id` / `/prod/...`

---

## 運用上の推奨

- SSM パラメータパスは環境ごとに分ける（dev/stg/prod）
- Token ローテーション（更新）手順を `runbook.md` に追記する
- 変更後は手動実行で投稿先と文面を確認する

---

## 免責・スコープ

- 本プロジェクトはサンプル/ポートフォリオとしての実装を想定しています
- 実運用では、組織のセキュリティ基準（監査、ログ、鍵管理、ネットワーク制約）に合わせて調整してください

---
