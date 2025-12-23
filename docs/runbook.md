# Runbook (Operations / Troubleshooting)

このドキュメントは、AWS Cost Notifier (Chatwork) の運用・障害対応手順をまとめたものです。  
「通知が来ない」「金額が変」「エラーが出た」などのケースで、どこを見ればよいかを順序立てて整理しています。

---

## 対象コンポーネント

- EventBridge Rule（スケジュール起動）
- Lambda（Cost Explorer取得・整形・Chatwork投稿）
- SSM Parameter Store（Chatwork token / room_id / USDJPY）
- CloudWatch Logs（実行ログ）

---

## まず最初に確認すること（共通）

1. 想定の実行時刻か
   - 毎日 09:00（JST）相当で起動する想定
   - EventBridge の cron は UTC 指定
2. Lambda が起動しているか
3. 起動しているのに通知が届かない場合は、Lambdaログで失敗地点を特定する

---

## 監視・確認ポイント（平常時）

- CloudWatch Logs を確認し、毎日1回の実行があること
- エラーが出ていないこと（HTTPError / ClientError / Timeout 等）
- 通知メッセージのフォーマットが崩れていないこと（テンプレ変更後）

---

## 障害対応の基本フロー

### Step 1: EventBridge が起動しているか
- EventBridge Rule が `ENABLED` か
- Rule の `ScheduleExpression` が想定通りか
- Target に Lambda が設定されているか

よくある原因:
- Rule が `DISABLED` になっている
- cron 式の勘違い（UTCで指定していることを忘れる）

---

### Step 2: Lambda が実行されているか
- CloudWatch Logs に該当時刻のログがあるか
- Lambda のメトリクス（Invocations / Errors）を確認

よくある原因:
- Lambda の実行がそもそもされていない（Rule→Permissionの問題）
- Lambda Permission が不足していて EventBridge から Invoke できない

---

### Step 3: Lambdaログで失敗地点を特定する
ログの流れ（正常系のイメージ）:
- start
- target period
- cost fetched
- message preview
- done

この流れのどこで止まっているかを見ると原因が絞れます。

---

## 代表的な障害と対処

### ケースA: 通知が来ない（ログもない）
症状:
- Chatworkに通知が届かない
- CloudWatch Logsにも実行ログがない

確認:
1. EventBridge Rule が有効か
2. スケジュールが正しいか（UTCで指定しているか）
3. Rule のターゲットが Lambda になっているか

対処:
- Rule を ENABLED にする
- `ScheduleExpression` を見直す
  - 09:00 JST = 00:00 UTC → `cron(0 0 * * ? *)`
- Target 設定を修正する

---

### ケースB: Lambdaは動いているがChatworkに通知が来ない
症状:
- CloudWatch Logsに実行ログはある
- Chatworkには投稿されない

原因候補:
- Chatwork Token が誤っている / 期限切れ
- Room ID が誤っている
- Chatwork API が一時的に失敗（レート制限、HTTPエラー等）

確認:
- CloudWatch Logs に `Chatwork HTTPError` が出ていないか
  - 401/403: Token不正や権限
  - 404: Room ID 不正
  - 429: レート制限
  - 5xx: Chatwork側障害

対処:
- SSM の Token を更新（SecureString）
- SSM の Room ID を修正
- 429 の場合は実行頻度が1日1回なら通常起きにくいが、再実行を急がず間隔を空ける

---

### ケースC: SSM Parameter Store の取得で失敗する
症状:
- ログに `SSM get_parameter failed` が出る

原因候補:
- パスが間違っている（環境変数で渡しているパスが誤り）
- パラメータが存在しない
- SecureString の復号に必要な権限が不足

確認:
- `SSM_CHATWORK_TOKEN_PATH` / `SSM_CHATWORK_ROOM_ID_PATH` が正しいか
- Parameter Store に該当Nameが存在するか
- IAM Role に `ssm:GetParameter` があるか
- SecureString の場合 `kms:Decrypt` があるか

対処:
- CloudFormation パラメータ（SSMパス）を修正して再デプロイ
- SSM 側のパラメータを作成/更新
- IAM 権限を見直す（最小権限）

---

### ケースD: Cost Explorer の取得で失敗する
症状:
- `ce:GetCostAndUsage` が失敗する

原因候補:
- IAM 権限不足
- Cost Explorer が使えない（アカウント設定/権限）
- 取得期間が想定外（タイムゾーン、日付計算）

確認:
- Lambda Role に `ce:GetCostAndUsage` があるか
- 対象アカウントが支払アカウントであるか（Organizations配下含む要件）
- ログの `target period` が前日になっているか

対処:
- IAM 権限を追加/修正
- 支払アカウントで実行するように構成を変更
- タイムゾーン設定（`TIMEZONE=Asia/Tokyo`）を再確認

---

### ケースE: 金額が0、または前日分が反映されない
症状:
- 合計が0
- サービス別が少ない/不自然
- 前日分が確定していないように見える

原因候補:
- Cost Explorer のデータ反映遅延（よくある）
- 対象期間がズレている（UTC/JSTの誤認）
- 請求データの粒度・遅延で「前日が0に見える」ことがある

確認:
- ログの `target period` が想定の前日か
- 数日分の推移を見て、1日遅れて反映されていないか
- Cost Explorer コンソール側でも同様か

対処:
- 仕様としてREADMEに明記（反映遅延は起き得る）
- 「前日」ではなく「2日前」を送る運用にする（要件次第）
- 再実行を入れる（EventBridgeでリトライ/別スケジュール）などを検討

---

### ケースF: JPY表示がおかしい（換算が効いていない）
症状:
- `JPY` と表示しているが、値がUSD相当っぽい
- 逆に桁が大きすぎる/小さすぎる

原因候補:
- Cost Explorer の unit が USD なのに、USDJPYレートが取得できていない
- SSM の `/cost-notifier/settings/usd_jpy_rate` が未設定/不正値

確認:
- ログの `unit` が `USD` になっていないか
- `Failed to load usd_jpy_rate` の警告が出ていないか
- SSM のレート値が数値として正しいか（例: 150.0）

対処:
- SSM にレートを登録/修正
- 仕様上、レートが取れないときはエラーにする方針に変える（運用判断）
- そもそも請求通貨がJPYで返る環境なら換算不要（運用を簡略化）

---

## 迅速な切り分け用チェックリスト

- EventBridge Rule は ENABLED か
- Rule の cron は UTC で指定しているか（09:00 JST = 00:00 UTC）
- Lambda のログが該当時刻にあるか
- SSM のパスは正しいか（存在するか）
- SecureString の復号（kms:Decrypt）は通るか
- Cost Explorer は取得できているか（権限・支払アカウント）
- Chatwork API のHTTPステータスは何か（401/404/429/5xx）

---

## 手動実行（臨時対応）

緊急時に手動で通知したい場合：

- Lambda コンソールからテスト実行（eventは空でOK）
- もしくは AWS CLI で invoke（権限がある場合）

手動実行後は CloudWatch Logs を確認し、投稿が成功しているか確認します。

---

## 変更作業時の注意（テンプレ/文面）

- `src/parameters.json` の変更は、zip に同梱されるため `package.sh` → S3 upload が必要です
- CloudFormation テンプレの変更は `deploy.sh` で再デプロイします
- 変更後は必ず1回手動実行してフォーマット崩れを確認してください

---
