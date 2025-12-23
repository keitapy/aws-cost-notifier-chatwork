# src/app.py
# -*- coding: utf-8 -*-
"""
AWS Cost Notifier (Chatwork)
- Cost Explorer で「前日分」の合計とサービス別内訳を取得し、Chatworkへ投稿します。
- メッセージ文面や表示フォーマットは parameters.json で管理します。

前提:
- 本Lambdaは原則「支払アカウント（Payer / 管理アカウント）」上で動かし、Organizations配下のコストを含める想定です。
- Chatwork token / room_id / USDJPYレートなどは SSM Parameter Store から取得します。
"""

import json
import logging
import os
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP, ROUND_HALF_EVEN, ROUND_DOWN, ROUND_UP
from zoneinfo import ZoneInfo

import boto3
from botocore.exceptions import ClientError
from urllib import request, parse, error as url_error

logger = logging.getLogger()
logger.setLevel(logging.INFO)


# -----------------------------
# 環境変数キー（CloudFormationの Environment.Variables で渡す）
# -----------------------------
ENV_SSM_CHATWORK_TOKEN_PATH = "SSM_CHATWORK_TOKEN_PATH"
ENV_SSM_CHATWORK_ROOM_ID_PATH = "SSM_CHATWORK_ROOM_ID_PATH"
ENV_SSM_USD_JPY_RATE_PATH = "SSM_USD_JPY_RATE_PATH"

ENV_TIMEZONE = "TIMEZONE"         # 例: Asia/Tokyo
ENV_CURRENCY = "CURRENCY"         # 例: JPY
ENV_COST_METRIC = "COST_METRIC"   # 例: UnblendedCost
ENV_TOP_SERVICES = "TOP_SERVICES" # 例: 15


class AppConfig:
    """
    設定値をまとめて持つだけの「入れ物」。
    Env/parameters.json から集めた値をここに詰めて、以降の処理を読みやすくする。
    """
    def __init__(
        self,
        timezone,
        desired_currency,
        cost_metric,
        top_services,
        message_template,
        service_line_template,
        service_header_template,
        amount_decimals_jpy,
        amount_decimals_usd,
        amount_rounding_mode,
    ):
        self.timezone = timezone
        self.desired_currency = desired_currency
        self.cost_metric = cost_metric
        self.top_services = top_services
        self.message_template = message_template
        self.service_line_template = service_line_template
        self.service_header_template = service_header_template
        self.amount_decimals_jpy = amount_decimals_jpy
        self.amount_decimals_usd = amount_decimals_usd
        self.amount_rounding_mode = amount_rounding_mode


# -----------------------------
# parameters.json の読み込み
# -----------------------------
def load_local_parameters_json():
    """
    Lambdaのデプロイパッケージ内に含める parameters.json を読み込みます。
    - 例: src/parameters.json をzipに含める
    """
    current_dir = os.path.dirname(os.path.abspath(__file__))
    json_path = os.path.join(current_dir, "parameters.json")

    try:
        with open(json_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        logger.error("parameters.json が見つかりません: %s", json_path)
        raise
    except json.JSONDecodeError as e:
        logger.error("parameters.json のJSON形式が不正です: %s", e)
        raise


def build_app_config(parameters_json):
    """
    環境変数と parameters.json をマージしてアプリ設定を作ります。

    運用で変えそうな値:
      - 環境変数（CloudFormation Parameters → Lambda env）で渡す

    文面/フォーマット:
      - parameters.json 側で管理
    """
    timezone = os.getenv(ENV_TIMEZONE, "Asia/Tokyo")
    desired_currency = os.getenv(ENV_CURRENCY, "JPY")
    cost_metric = os.getenv(ENV_COST_METRIC, "UnblendedCost")

    # TOP_SERVICES は env 優先。なければ parameters.json の settings を参照
    top_services_env = os.getenv(ENV_TOP_SERVICES)
    if top_services_env is not None:
        top_services = int(top_services_env)
    else:
        top_services = int(parameters_json.get("settings", {}).get("top_services", 15))

    msg = parameters_json.get("message", {})
    fmt = parameters_json.get("format", {})

    message_template = msg.get(
        "template",
        "AWS Cost ({target_date})\nTotal: {total_amount} {currency}\n\n{service_header}\n{service_lines}",
    )
    service_header_template = msg.get("service_header", "By Service (Top {top_n})")
    service_line_template = msg.get("service_line", "- {service_name}: {amount} {currency}")

    amount_decimals_jpy = int(fmt.get("amount_decimals_jpy", 0))
    amount_decimals_usd = int(fmt.get("amount_decimals_usd", 2))
    amount_rounding_mode = fmt.get("rounding", "ROUND_HALF_UP")

    return AppConfig(
        timezone=timezone,
        desired_currency=desired_currency,
        cost_metric=cost_metric,
        top_services=top_services,
        message_template=message_template,
        service_line_template=service_line_template,
        service_header_template=service_header_template,
        amount_decimals_jpy=amount_decimals_jpy,
        amount_decimals_usd=amount_decimals_usd,
        amount_rounding_mode=amount_rounding_mode,
    )


# -----------------------------
# SSM Parameter Store
# -----------------------------
def get_ssm_parameter(ssm_client, name, with_decryption):
    try:
        resp = ssm_client.get_parameter(Name=name, WithDecryption=with_decryption)
        return resp["Parameter"]["Value"]
    except ClientError as e:
        logger.error("SSM get_parameter failed: name=%s, error=%s", name, e)
        raise


# -----------------------------
# 日付計算（前日）
# -----------------------------
def compute_yesterday_period(timezone):
    """
    Cost Explorer の TimePeriod は end が排他的（exclusive）です。
    - 例: 2025-12-22 の1日分なら Start=2025-12-22, End=2025-12-23
    """
    tz = ZoneInfo(timezone)
    now_local = datetime.now(tz)
    today_local = now_local.date()
    target_date = today_local - timedelta(days=1)

    start_str = target_date.isoformat()
    end_str = today_local.isoformat()  # exclusive
    target_date_str = target_date.isoformat()
    return start_str, end_str, target_date_str


# -----------------------------
# Cost Explorer 取得
# -----------------------------
def fetch_total_cost(ce_client, start_date, end_date, metric):
    """
    合計金額の取得（GroupByなし）
    """
    resp = ce_client.get_cost_and_usage(
        TimePeriod={"Start": start_date, "End": end_date},
        Granularity="DAILY",
        Metrics=[metric],
    )
    results = resp.get("ResultsByTime", [])
    if not results:
        return Decimal("0"), ""

    day = results[0]
    metric_obj = day.get("Total", {}).get(metric, {})
    amount = Decimal(metric_obj.get("Amount", "0"))
    unit = metric_obj.get("Unit", "")
    return amount, unit


def fetch_cost_by_service(ce_client, start_date, end_date, metric):
    """
    サービス別内訳の取得（GroupBy=SERVICE）
    戻り値:
      - [(service_name, amount), ...]
      - unit
    """
    resp = ce_client.get_cost_and_usage(
        TimePeriod={"Start": start_date, "End": end_date},
        Granularity="DAILY",
        Metrics=[metric],
        GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
    )
    results = resp.get("ResultsByTime", [])
    if not results:
        return [], ""

    groups = results[0].get("Groups", [])
    items = []
    unit = ""

    for g in groups:
        keys = g.get("Keys", [])
        service_name = keys[0] if keys else "Unknown"
        m = g.get("Metrics", {}).get(metric, {})
        amount = Decimal(m.get("Amount", "0"))
        unit = m.get("Unit", unit)
        items.append((service_name, amount))

    return items, unit


# -----------------------------
# 通貨換算（USD -> JPY の固定レート想定）
# -----------------------------
def convert_amounts_if_needed(amounts, total, source_unit, desired_currency, usd_jpy_rate):
    """
    Cost Explorer の unit と desired_currency が異なる場合に換算します。
    今回は「JPYで送りたい」前提なので、source=USD -> desired=JPY のみ想定。
    """
    if not source_unit:
        logger.warning("Cost Explorer unit is empty. Skip conversion.")
        return amounts, total, desired_currency

    if source_unit == desired_currency:
        return amounts, total, desired_currency

    if source_unit == "USD" and desired_currency == "JPY":
        if usd_jpy_rate is None:
            raise ValueError("USD->JPY conversion requested but usd_jpy_rate is not provided.")
        converted_items = [(name, (amt * usd_jpy_rate)) for name, amt in amounts]
        converted_total = total * usd_jpy_rate
        return converted_items, converted_total, "JPY"

    logger.warning("Unsupported currency conversion: %s -> %s (no conversion applied)", source_unit, desired_currency)
    return amounts, total, source_unit


def quantize_amount(value, decimals, rounding_mode):
    """
    表示用に丸める（Decimalで扱い、float誤差を避ける）
    """
    if decimals == 0:
        quant = Decimal("1")
    else:
        quant = Decimal("0." + ("0" * (decimals - 1)) + "1")

    rounding_map = {
        "ROUND_HALF_UP": ROUND_HALF_UP,
        "ROUND_HALF_EVEN": ROUND_HALF_EVEN,
        "ROUND_DOWN": ROUND_DOWN,
        "ROUND_UP": ROUND_UP,
    }
    rounding = rounding_map.get(rounding_mode, ROUND_HALF_UP)
    return value.quantize(quant, rounding=rounding)


def format_amount(value, currency, config):
    """
    通貨に応じて小数桁を切り替え
    """
    if currency == "JPY":
        decimals = config.amount_decimals_jpy
    else:
        decimals = config.amount_decimals_usd

    rounded = quantize_amount(value, decimals, config.amount_rounding_mode)

    # カンマ区切り（JPYは小数なしが一般的）
    if decimals == 0:
        return f"{int(rounded):,}"
    return f"{rounded:,.{decimals}f}"


# -----------------------------
# Chatwork 投稿
# -----------------------------
def post_to_chatwork(chatwork_token, room_id, message):
    """
    Chatwork API:
      POST https://api.chatwork.com/v2/rooms/{room_id}/messages
      header: X-ChatWorkToken
      body: body=<message>
    """
    url = f"https://api.chatwork.com/v2/rooms/{room_id}/messages"
    headers = {"X-ChatWorkToken": chatwork_token}
    data = parse.urlencode({"body": message}).encode("utf-8")

    req = request.Request(url=url, data=data, headers=headers, method="POST")
    try:
        with request.urlopen(req, timeout=10) as resp:
            status = resp.getcode()
            if status < 200 or status >= 300:
                raise RuntimeError(f"Chatwork API returned non-2xx: {status}")
    except url_error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if hasattr(e, "read") else ""
        logger.error("Chatwork HTTPError: status=%s, body=%s", e.code, body)
        raise
    except url_error.URLError as e:
        logger.error("Chatwork URLError: %s", e)
        raise


# -----------------------------
# メッセージ作成
# -----------------------------
def build_chatwork_message(config, target_date_str, total_amount, service_costs, currency_label):
    total_str = format_amount(total_amount, currency_label, config)

    # サービス別を金額降順にして上位N件
    sorted_services = sorted(service_costs, key=lambda x: x[1], reverse=True)
    top_items = sorted_services[: config.top_services]

    service_lines = []
    for service_name, amount in top_items:
        service_lines.append(
            config.service_line_template.format(
                service_name=service_name,
                amount=format_amount(amount, currency_label, config),
                currency=currency_label,
            )
        )

    header = config.service_header_template.format(top_n=config.top_services)
    message = config.message_template.format(
        target_date=target_date_str,
        total_amount=total_str,
        currency=currency_label,
        metric=config.cost_metric,
        service_header=header,
        service_lines="\n".join(service_lines) if service_lines else "(no data)",
        top_n=config.top_services,
    )
    return message


# -----------------------------
# Lambda handler
# -----------------------------
def lambda_handler(event, context):
    """
    EventBridge（スケジュール）から起動される想定。

    処理の流れ:
      1) parameters.json 読み込み（文面/フォーマット）
      2) SSM から Chatwork token/room_id（+必要ならUSDJPYレート）取得
      3) Cost Explorer で前日分の合計＆サービス別を取得
      4) JPY換算（必要な場合）
      5) Chatworkへ投稿
    """
    logger.info("start: event=%s", json.dumps(event, ensure_ascii=False))

    # 1) parameters.json
    parameters_json = load_local_parameters_json()
    config = build_app_config(parameters_json)

    # 2) SSM
    ssm_token_path = os.getenv(ENV_SSM_CHATWORK_TOKEN_PATH)
    ssm_room_path = os.getenv(ENV_SSM_CHATWORK_ROOM_ID_PATH)
    ssm_rate_path = os.getenv(ENV_SSM_USD_JPY_RATE_PATH)

    if not ssm_token_path or not ssm_room_path:
        raise ValueError("Missing required env vars: SSM_CHATWORK_TOKEN_PATH / SSM_CHATWORK_ROOM_ID_PATH")

    ssm_client = boto3.client("ssm")
    chatwork_token = get_ssm_parameter(ssm_client, ssm_token_path, with_decryption=True)
    chatwork_room_id = get_ssm_parameter(ssm_client, ssm_room_path, with_decryption=False)

    usd_jpy_rate = None
    if ssm_rate_path:
        # JPY出力を行う場合、USDで返ってきた時の換算に使う（固定レート想定）
        try:
            rate_str = get_ssm_parameter(ssm_client, ssm_rate_path, with_decryption=False)
            usd_jpy_rate = Decimal(rate_str)
        except Exception:
            # レートが無いと困るのは「USD->JPY換算が必要な時」だけなので、ここでは警告に留める
            logger.warning("Failed to load usd_jpy_rate from SSM. Path=%s", ssm_rate_path)

    # 3) 前日期間（JST基準で前日を決める）
    start_date, end_date, target_date_str = compute_yesterday_period(config.timezone)
    logger.info("target period: start=%s end=%s (timezone=%s)", start_date, end_date, config.timezone)

    # 4) Cost Explorer
    ce_client = boto3.client("ce")

    total_amount, total_unit = fetch_total_cost(
        ce_client=ce_client,
        start_date=start_date,
        end_date=end_date,
        metric=config.cost_metric,
    )
    service_costs, service_unit = fetch_cost_by_service(
        ce_client=ce_client,
        start_date=start_date,
        end_date=end_date,
        metric=config.cost_metric,
    )

    # unit は通常一致する想定。念のため優先順をつける
    source_unit = total_unit or service_unit
    logger.info("cost fetched: total=%s unit=%s service_items=%d", str(total_amount), source_unit, len(service_costs))

    # 5) 通貨変換（必要な場合のみ）
    service_costs_conv, total_amount_conv, currency_label = convert_amounts_if_needed(
        amounts=service_costs,
        total=total_amount,
        source_unit=source_unit,
        desired_currency=config.desired_currency,
        usd_jpy_rate=usd_jpy_rate,
    )

    # 6) メッセージ作成
    message = build_chatwork_message(
        config=config,
        target_date_str=target_date_str,
        total_amount=total_amount_conv,
        service_costs=service_costs_conv,
        currency_label=currency_label,
    )
    logger.info("message preview (first 200 chars): %s", message[:200])

    # 7) Chatwork 投稿
    post_to_chatwork(
        chatwork_token=chatwork_token,
        room_id=chatwork_room_id,
        message=message,
    )

    logger.info("done")
    return {
        "status": "ok",
        "target_date": target_date_str,
        "currency": currency_label,
        "metric": config.cost_metric,
        "top_services": config.top_services,
    }
