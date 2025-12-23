# Architecture

このプロジェクトは、AWS Cost Explorer から「前日分の利用コスト（合計＋サービス別）」を取得し、Chatwork に通知する仕組みです。  
CloudFormation でインフラを作成し、EventBridge のスケジュールで Lambda を毎日定時実行します。

---

## 目的と方針

- 毎日 9:00（JST）に、前日分のコストを Chatwork に自動通知する
- 通知メッセージの文面・フォーマットは `src/parameters.json` で管理し、コード改修なしで調整しやすくする
- Secrets（Chatwork Token 等）は Git に置かず、SSM Parameter Store（SecureString）で管理する
- 複数アカウント（AWS Organizations 配下）のコストを含めるため、原則として支払（Payer）アカウントで実行する

---

## 全体構成

- EventBridge Rule（スケジュール）
  - 毎日 09:00（JST）相当の時刻に Lambda を起動
- AWS Lambda
  - SSM から Chatwork Token / Room ID / USDJPY レート（任意）を取得
  - Cost Explorer から前日分コストを取得（合計・サービス別）
  - 必要に応じて USD → JPY 換算（固定レート）
  - Chatwork API を呼び出して投稿
- SSM Parameter Store
  - `SecureString`: Chatwork Token
  - `String`: Room ID, USDJPY レート など
- CloudWatch Logs
  - Lambda 実行ログ（保持期間は CloudFormation パラメータで制御）

---

## 処理フロー（概要）

1. EventBridge がスケジュールに従って Lambda を起動する
2. Lambda が `src/parameters.json` を読み込み、メッセージテンプレートや表示設定をロードする
3. Lambda が SSM Parameter Store から以下を取得する
   - Chatwork Token（SecureString）
   - Chatwork Room ID（String）
   - USD/JPY レート（String、任意）
4. Lambda が JST 基準で「前日」を決め、Cost Explorer に日付（Start/End）を渡して取得する
   - 合計（GroupByなし）
   - サービス別（GroupBy = SERVICE）
5. Cost Explorer の返却通貨が USD の場合、SSMの固定レートで JPY に換算する
6. テンプレートに当てはめてメッセージを生成し、Chatwork API へ投稿する
7. 結果を CloudWatch Logs に出力し終了する

---

## スケジュール（09:00 JST）

EventBridge の cron は UTC 指定です。  
09:00 JST = 00:00 UTC のため、デフォルトでは以下を使用します。

- `cron(0 0 * * ? *)`

---

## コスト取得の範囲（Organizations 配下を含める）

Organizations 配下アカウントのコストを含める場合、基本は以下の考え方になります。

- 支払（Payer）アカウント側で Cost Explorer を参照して集計する
- メンバーアカウント単体で実行すると、参照できる範囲が限定される場合がある

運用としては「このLambdaは支払アカウントで動かす」前提が最も分かりやすいです。

---

## 設定の責務分離

このプロジェクトでは「何をどこに置くか」を以下のように分けています。

### `src/parameters.json` に置くもの（文面・表示）
- Chatwork に投稿するメッセージテンプレート
- サービス別の1行フォーマット
- 小数点桁数、丸めなどの表示フォーマット

理由:
- 文面や見せ方の変更は頻繁に起きやすい
- コードを触らずに差し替えできると運用が楽

### SSM Parameter Store に置くもの（Secrets・環境依存）
- Chatwork Token（SecureString）
- Chatwork Room ID（String）
- USD/JPY レート（String、固定レート運用の場合）

理由:
- Git 管理から切り離し、安全に差し替えできる

### CloudFormation Parameters / Lambda env に置くもの（環境差分）
- スケジュール（ScheduleExpression）
- ログ保持期間（LogRetentionDays）
- Cost Metric（UnblendedCost など）
- SSM パス（/cost-notifier/...）

理由:
- 環境（dev/stg/prod）ごとに変えたい可能性がある
- テンプレート自体は共通にして、値を差し替えられるようにする

---

## セキュリティの考え方

- Chatwork Token は必ず SSM SecureString に保存する
- Lambda ロールは最小権限を基本とする
  - `ce:GetCostAndUsage`
  - `ssm:GetParameter` / `ssm:GetParameters`
  - `kms:Decrypt`（SecureString 復号）
  - CloudWatch Logs への出力権限

詳細は `docs/security.md` を参照してください。

---

## 障害時の切り分けポイント

- EventBridge から起動されているか（Rule が ENABLED か）
- Lambda の CloudWatch Logs にエラーが出ていないか
  - SSM のパス誤り（パラメータが見つからない）
  - KMS 復号不可（権限不足）
  - Cost Explorer の取得失敗（権限・対象期間）
  - Chatwork API の認証失敗 / レート制限 / ネットワーク

詳細手順は `docs/runbook.md` にまとめます。

---
